"""Immutable, versioned Result Projection artifacts over persisted facts."""

from __future__ import annotations

import hashlib
import json
import logging
import os
import sqlite3
import tempfile
import uuid
from dataclasses import dataclass
from pathlib import Path

from perf_benchmark.results.formulas import FORMULA_VERSION
from perf_benchmark.core.diagnostics import persisted_error, sanitize_persisted
from perf_benchmark.results.projection import TrialProjection, TrialProjectionRequest
from perf_benchmark.results.repetitions import aggregate_repetitions
from perf_benchmark.results.run_projection import complete_run_projection
from perf_benchmark.results.schema import ResultDatabase, initialize_schema


_LOG = logging.getLogger(__name__)


PROJECTION_SCHEMA_VERSION = "result-projection-v4"

_FACT_TABLES = tuple(
    "runs run_artifacts trials scheduling_facts logical_requests request_results arrival_facts session_results "
    "metric_samples metric_points trial_windows".split()
)

_FACT_ORDER = {
    "runs": "run_id",
    "run_artifacts": "run_id, kind, identity",
    "trials": "trial_id",
    "scheduling_facts": "trial_id, execution",
    "logical_requests": "request_id",
    "request_results": "attempt_id",
    "arrival_facts": "event_id",
    "session_results": "session_id",
    "metric_samples": "trial_id, request_id, metric, formula_version, value",
    "metric_points": ("trial_id, scope, scope_id, window, metric, statistic, formula_version"),
    "trial_windows": ("trial_id, window, formula_version"),
}

_PROJECTION_CONTENT_TABLES = (
    "schema_info",
    *_FACT_TABLES,
    "result_outbox",
    "post_process_executions",
    "projection_metadata",
)
_PROJECTION_CONTENT_ORDER = {
    "schema_info": "version",
    **_FACT_ORDER,
    "result_outbox": "outbox_id",
    "post_process_executions": "execution_id",
    "projection_metadata": "rowid",
}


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
    delivery_kinds: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if not self.contract_version or not self.formula_identity:
            raise ValueError("Projection contract and formula identities must not be empty")
        if self.scope not in {"run", "trial"}:
            raise ValueError("Projection scope must be run or trial")
        normalized = tuple(sorted(set(self.delivery_kinds)))
        if any(not item for item in normalized):
            raise ValueError("Projection delivery kinds must not be empty")
        object.__setattr__(self, "delivery_kinds", normalized)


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
        _LOG.info(
            "result_projection_begin run_id=%s scope=%s scope_id=%s contract=%s diagnostic=%s",
            facts.run_id,
            contract.scope,
            scope_id,
            contract.contract_version,
            contract.diagnostic,
        )
        with sqlite3.connect(self.executions) as connection:
            connection.execute(
                "INSERT INTO projection_executions VALUES (?, ?, ?, ?, ?, 'running', NULL, "
                "NULL, CURRENT_TIMESTAMP, NULL)",
                (
                    execution_id,
                    "pending",
                    contract.contract_version,
                    contract.formula_identity,
                    scope_id,
                ),
            )
        try:
            facts_identity, complete = _facts_identity(facts, contract.scope, scope_id)
            if not complete and not contract.diagnostic:
                raise RuntimeError("formal Result Projection requires complete persisted facts")
            projection_id = _projection_identity(
                facts_identity,
                contract.contract_version,
                contract.formula_identity,
                contract.scope,
                scope_id,
                contract.diagnostic,
                contract.delivery_kinds,
            )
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
            _verify_projection(
                target,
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
            _LOG.error(
                "result_projection_failed run_id=%s scope_id=%s error_type=%s",
                facts.run_id,
                scope_id,
                type(error).__name__,
            )
            raise
        _finish_execution(
            self.executions, execution_id, "succeeded", projection_id, None, facts_identity
        )
        _LOG.info(
            "result_projection_complete run_id=%s scope_id=%s projection_id=%s complete=%s",
            facts.run_id,
            scope_id,
            projection_id,
            complete,
        )
        return reference


def validate_result_projection(projection: ResultProjectionRef) -> None:
    """Require a projection reference to match its immutable published artifact."""

    if not isinstance(projection, ResultProjectionRef):
        raise TypeError("post-processing requires a Result Projection reference")
    path = projection.location.resolve()
    if not path.is_file():
        raise ValueError("Result Projection artifact does not exist")
    try:
        connection = sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True)
        try:
            rows = connection.execute("SELECT * FROM projection_metadata").fetchall()
            if len(rows) != 1:
                raise ValueError("Result Projection metadata is missing or ambiguous")
            row = rows[0]
            if (
                row[:5]
                != (
                    PROJECTION_SCHEMA_VERSION,
                    projection.projection_id,
                    projection.facts_identity,
                    projection.contract_version,
                    projection.formula_identity,
                )
                or row[6] != projection.scope_id
            ):
                raise ValueError("Result Projection identity does not match its metadata")
            if row[5] not in {"run", "trial"} or row[7] not in {0, 1} or row[9] not in {0, 1}:
                raise ValueError("Result Projection metadata is invalid")
            if row[7] == 0 and row[9] == 0:
                raise ValueError("formal Result Projection cannot be incomplete")
            try:
                raw_delivery_kinds = json.loads(row[8])
            except (TypeError, json.JSONDecodeError) as error:
                raise ValueError("Result Projection delivery identity is invalid") from error
            if not isinstance(raw_delivery_kinds, list):
                raise ValueError("Result Projection delivery identity is invalid")
            delivery_kinds = tuple(raw_delivery_kinds)
            if (
                any(not isinstance(kind, str) or not kind for kind in delivery_kinds)
                or tuple(sorted(set(delivery_kinds))) != delivery_kinds
            ):
                raise ValueError("Result Projection delivery identity is invalid")
            expected_projection_id = _projection_identity(
                row[2], row[3], row[4], row[5], row[6], bool(row[7]), delivery_kinds
            )
            if row[1] != expected_projection_id:
                raise ValueError("Result Projection identity does not match its contract")
            if row[10] != _projection_content_identity(connection):
                raise ValueError("Result Projection content identity does not match its contents")
        finally:
            connection.close()
    except ValueError:
        raise
    except (OSError, sqlite3.DatabaseError) as error:
        raise ValueError(f"invalid Result Projection artifact: {error}") from error


def _facts_identity(facts: PersistedRunFactsRef, scope: str, scope_id: str) -> tuple[str, bool]:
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
        digest.update(b"persisted-run-facts-v1\0")
        for table in _FACT_TABLES:
            columns = tuple(row[1] for row in connection.execute(f"PRAGMA table_info({table})"))
            digest.update(table.encode())
            digest.update(json.dumps(columns, separators=(",", ":")).encode())
            digest.update(b"\0")
            query, parameters = _scope_query(table, facts.run_id, trials)
            for row in connection.execute(query, parameters):
                digest.update(json.dumps(tuple(row), default=str, separators=(",", ":")).encode())
                digest.update(b"\0")
    return digest.hexdigest(), complete


def _projection_identity(
    facts_identity: str,
    contract_version: str,
    formula_identity: str,
    scope: str,
    scope_id: str,
    diagnostic: bool,
    delivery_kinds: tuple[str, ...],
) -> str:
    delivery_json = json.dumps(delivery_kinds, separators=(",", ":"))
    return hashlib.sha256(
        f"{PROJECTION_SCHEMA_VERSION}\0{facts_identity}\0{contract_version}\0"
        f"{formula_identity}\0{scope}\0{scope_id}\0"
        f"diagnostic={diagnostic}\0delivery={delivery_json}".encode()
    ).hexdigest()


def _scope_query(
    table: str, run_id: str, trial_ids: tuple[str, ...]
) -> tuple[str, tuple[str, ...]]:
    order = _FACT_ORDER[table]
    if table in {"runs", "run_artifacts"}:
        return f"SELECT * FROM {table} WHERE run_id = ? ORDER BY {order}", (run_id,)
    if table == "trials":
        placeholders = ",".join("?" for _ in trial_ids)
        return (
            f"SELECT * FROM trials WHERE run_id = ? AND trial_id IN ({placeholders}) "
            f"ORDER BY {order}",
            (run_id, *trial_ids),
        )
    placeholders = ",".join("?" for _ in trial_ids)
    return (
        f"SELECT * FROM {table} WHERE trial_id IN ({placeholders}) ORDER BY {order}",
        trial_ids,
    )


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
        initialize_schema(output)
        trial_ids = tuple(
            row[0]
            for row in source.execute(
                "SELECT trial_id FROM trials WHERE run_id = ? "
                + ("ORDER BY trial_id" if contract.scope == "run" else "AND trial_id = ?"),
                (facts.run_id,) if contract.scope == "run" else (facts.run_id, scope_id),
            )
        )
        _copy_projection_facts(output, source, facts.run_id, trial_ids, contract)
        outbox_kinds = contract.delivery_kinds
        output.commit()
        output.close()
        source.close()
        if contract.formula_identity == FORMULA_VERSION:
            _recompute_current_formula(staging, trial_ids)
            if contract.scope == "run":
                _recompute_run_aggregates(staging, facts.run_id)
        projection_database = ResultDatabase(staging)
        output = sqlite3.connect(staging)
        output.executescript(
            """
            CREATE TABLE projection_metadata (
              schema_version TEXT NOT NULL, projection_id TEXT NOT NULL,
              facts_identity TEXT NOT NULL, contract_version TEXT NOT NULL,
              formula_identity TEXT NOT NULL, scope TEXT NOT NULL,
              scope_id TEXT NOT NULL, diagnostic INTEGER NOT NULL,
              delivery_kinds_json TEXT NOT NULL, complete INTEGER NOT NULL,
              content_identity TEXT NOT NULL
            );
            CREATE VIEW projected_metric_points AS
              SELECT trial_id, scope, scope_id, window, metric, statistic, value,
                     unit, formula_version, availability
              FROM metric_points;
            """
        )
        output.execute(
            "INSERT INTO projection_metadata VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                PROJECTION_SCHEMA_VERSION,
                projection_id,
                facts_identity,
                contract.contract_version,
                contract.formula_identity,
                contract.scope,
                scope_id,
                int(contract.diagnostic),
                json.dumps(contract.delivery_kinds, separators=(",", ":")),
                int(complete),
                "",
            ),
        )
        output.commit()
        output.close()
        if outbox_kinds and contract.scope == "run":
            complete_run_projection(projection_database, facts.run_id, outbox_kinds)
        output = sqlite3.connect(staging)
        output.execute(
            "UPDATE projection_metadata SET content_identity = ?",
            (_projection_content_identity(output),),
        )
        output.commit()
        output.close()
        _checkpoint_projection(staging)
        os.replace(staging, target)
    except BaseException:
        output.close()
        source.close()
        staging.unlink(missing_ok=True)
        raise


def _copy_projection_facts(
    output: sqlite3.Connection,
    source: sqlite3.Connection,
    run_id: str,
    trial_ids: tuple[str, ...],
    contract: ProjectionContract,
) -> None:
    copied_formula_rows = 0
    for table in _FACT_TABLES:
        query, parameters = _scope_query(table, run_id, trial_ids)
        if table in {"metric_samples", "metric_points", "trial_windows"}:
            formula_versions = (
                {FORMULA_VERSION}
                if table == "metric_samples" and contract.formula_identity == FORMULA_VERSION
                else {FORMULA_VERSION}
                if table == "trial_windows" and contract.formula_identity == FORMULA_VERSION
                else {"event-v1", "repetition-v2"}
                if table == "metric_points" and contract.formula_identity == FORMULA_VERSION
                else {contract.formula_identity}
            )
            placeholders = ",".join("?" for _ in formula_versions)
            query = query.replace(
                " ORDER BY ",
                f" AND formula_version IN ({placeholders}) ORDER BY ",
            )
            parameters = (*parameters, *sorted(formula_versions))
        rows = source.execute(query, parameters)
        columns = tuple(row[1] for row in source.execute(f"PRAGMA table_info({table})"))
        column_sql = ", ".join(f'"{column}"' for column in columns)
        placeholders = ", ".join("?" for _ in columns)
        while batch := rows.fetchmany(1_000):
            batch = [_sanitize_fact_row(columns, row) for row in batch]
            output.executemany(
                f"INSERT INTO {table} ({column_sql}) VALUES ({placeholders})",
                batch,
            )
            if table == "metric_points":
                copied_formula_rows += len(batch)
    if (
        contract.formula_identity != FORMULA_VERSION
        and trial_ids
        and not copied_formula_rows
        and not contract.diagnostic
    ):
        raise ValueError(
            f"projection formula {contract.formula_identity!r} produced no metric facts"
        )


def _sanitize_fact_row(columns: tuple[str, ...], row: tuple[object, ...]) -> tuple[object, ...]:
    values = list(row)
    for index, column in enumerate(columns):
        value = values[index]
        if value is None:
            continue
        if column.endswith("_json"):
            try:
                values[index] = json.dumps(
                    sanitize_persisted(json.loads(str(value))),
                    ensure_ascii=False,
                    sort_keys=True,
                    separators=(",", ":"),
                )
            except (TypeError, ValueError, json.JSONDecodeError):
                values[index] = "{}"
        elif column in {"error", "error_message"}:
            values[index] = persisted_error(RuntimeError(str(value)))
    return tuple(values)


def _recompute_current_formula(path: Path, trial_ids: tuple[str, ...]) -> None:
    database = ResultDatabase(path)
    connection = database.connect()
    try:
        trial_facts = tuple(
            connection.execute(
                "SELECT COALESCE(measured_end_ns - measured_start_ns, steady_duration_ns, 1), "
                "diagnostics_json FROM trials WHERE trial_id = ?",
                (trial_id,),
            ).fetchone()
            for trial_id in trial_ids
        )
    finally:
        connection.close()
    projector = TrialProjection(database)
    for trial_id, (duration_ns, diagnostics_json) in zip(trial_ids, trial_facts, strict=True):
        diagnostics = json.loads(diagnostics_json) if diagnostics_json else {}
        if not isinstance(diagnostics, dict):
            diagnostics = {}
        projector.project(
            TrialProjectionRequest(
                trial_id,
                max(1, int(duration_ns)),
                diagnostics=diagnostics,
                persist_diagnostics=False,
                preserve_metric_samples=True,
                allow_incomplete=True,
            )
        )


def _recompute_run_aggregates(path: Path, run_id: str) -> None:
    connection = sqlite3.connect(path)
    try:
        row = connection.execute(
            "SELECT effective_config_json FROM runs WHERE run_id=?", (run_id,)
        ).fetchone()
    finally:
        connection.close()
    if row is None:
        raise KeyError(f"unknown Run facts: {run_id!r}")
    config = json.loads(row[0])
    workload = config.get("workload")
    if not isinstance(workload, dict):
        return
    trials = workload.get("trials", {})
    if "repetitions" not in trials:
        return
    aggregate_repetitions(
        ResultDatabase(path),
        run_id,
        expected_repetitions=int(trials["repetitions"]),
        seed=int(config.get("seed", 2024)),
    )


def _checkpoint_projection(path: Path) -> None:
    connection = sqlite3.connect(path)
    try:
        busy, _, _ = connection.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()
        if busy:
            raise RuntimeError("projection database remained busy during atomic publication")
    finally:
        connection.close()


def _projection_content_identity(connection: sqlite3.Connection) -> str:
    digest = hashlib.sha256(b"result-projection-content-v2\0")
    for table in _PROJECTION_CONTENT_TABLES:
        columns = tuple(
            row[1]
            for row in connection.execute(f"PRAGMA table_info({table})")
            if not (table == "projection_metadata" and row[1] == "content_identity")
        )
        if not columns:
            raise RuntimeError(f"projection content table is missing: {table}")
        digest.update(table.encode())
        digest.update(json.dumps(columns, separators=(",", ":")).encode())
        digest.update(b"\0")
        column_sql = ", ".join(f'"{column}"' for column in columns)
        for row in connection.execute(
            f"SELECT {column_sql} FROM {table} ORDER BY {_PROJECTION_CONTENT_ORDER[table]}"
        ):
            digest.update(json.dumps(tuple(row), default=str, separators=(",", ":")).encode())
            digest.update(b"\0")
    return digest.hexdigest()


def _verify_projection(
    path: Path,
    projection_id: str,
    facts_identity: str,
    contract: ProjectionContract,
    scope_id: str,
    complete: bool,
) -> None:
    expected = (
        PROJECTION_SCHEMA_VERSION,
        projection_id,
        facts_identity,
        contract.contract_version,
        contract.formula_identity,
        contract.scope,
        scope_id,
        int(contract.diagnostic),
        json.dumps(contract.delivery_kinds, separators=(",", ":")),
        int(complete),
    )
    try:
        connection = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)
        try:
            if connection.execute("PRAGMA quick_check").fetchone() != ("ok",):
                raise RuntimeError("SQLite integrity check failed")
            rows = connection.execute("SELECT * FROM projection_metadata").fetchall()
            if len(rows) != 1 or rows[0][:-1] != expected:
                raise RuntimeError("projection metadata does not match its identity")
            if rows[0][-1] != _projection_content_identity(connection):
                raise RuntimeError("projection content identity does not match its contents")
            if connection.execute(
                "SELECT type FROM sqlite_master WHERE name='projected_metric_points'"
            ).fetchone() != ("view",):
                raise RuntimeError("projected metric view is missing")
        finally:
            connection.close()
    except (sqlite3.DatabaseError, RuntimeError) as error:
        raise RuntimeError(f"invalid existing Result Projection: {error}") from error


def _finish_execution(
    path, execution_id, status, projection_id, diagnostic, facts_identity=None
) -> None:
    with sqlite3.connect(path) as connection:
        connection.execute(
            "UPDATE projection_executions SET status = ?, projection_id = ?, diagnostic = ?, "
            "facts_identity=COALESCE(?, facts_identity), "
            "completed_at = CURRENT_TIMESTAMP WHERE execution_id = ? AND status = 'running'",
            (status, projection_id, diagnostic, facts_identity, execution_id),
        )


__all__ = [
    "PROJECTION_SCHEMA_VERSION",
    "PersistedRunFactsRef",
    "ProjectionContract",
    "ResultProjectionRef",
    "ResultProjector",
    "validate_result_projection",
]
