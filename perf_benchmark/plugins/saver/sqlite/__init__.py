from __future__ import annotations

from collections.abc import Collection, Mapping
from dataclasses import asdict, is_dataclass
import json
from pathlib import Path
import sqlite3
from typing import Any, cast

from perf_benchmark.core.lifecycle import (
    SAVER_ARTIFACT_CREATED,
    SAVER_TRANSACTION_COMMITTED,
    SAVER_TRANSACTION_ROLLED_BACK,
    SAVER_TRANSACTION_STARTED,
)
from perf_benchmark.core.models import Run, Session, Trial
from perf_benchmark.pipeline.async_writer import (
    AsyncBatchWriter,
    BatchWriterOverloaded,
)
from perf_benchmark.pipeline.context import StageContext
from perf_benchmark.pipeline.contracts import (
    ComputedTurnResult,
    MetricPoint,
    MetricRecord,
    MetricWindowRecord,
    RunSummary,
    StatisticMetadata,
    SweepPointRecord,
    TrialRecord,
)
from perf_benchmark.pipeline.registry import PluginSpec, StageRegistry
from perf_benchmark.plugins.saver.sqlite.schema import (
    ResultDatabase,
    validate_result_database,
)


class SQLiteResultReader:
    def __init__(self, path: Path) -> None:
        self.path = path
        validate_result_database(path)

    @property
    def location(self) -> str:
        return str(self.path)

    def summary(self, run_id: str) -> RunSummary:
        with sqlite3.connect(self.path) as connection:
            run = connection.execute(
                "SELECT name,status,error FROM runs WHERE run_id=?",
                [run_id],
            ).fetchone()
            if run is None:
                raise ValueError(f"run not found: {run_id}")
            counts = connection.execute("""
                SELECT
                  (SELECT count(*) FROM trials WHERE run_id=?),
                  (SELECT count(*) FROM sessions s
                   JOIN trials t USING(trial_id) WHERE t.run_id=?),
                  (SELECT count(*) FROM turns u
                   JOIN sessions s USING(session_id)
                   JOIN trials t USING(trial_id) WHERE t.run_id=?),
                  (SELECT count(*) FROM metric_points WHERE run_id=?)
            """, [run_id, run_id, run_id, run_id]).fetchone()
        return {
            "run_id": run_id,
            "name": run[0],
            "status": run[1],
            "error": run[2],
            "trial_count": counts[0],
            "session_count": counts[1],
            "turn_count": counts[2],
            "metric_count": counts[3],
        }

    def trials(self, run_id: str) -> tuple[TrialRecord, ...]:
        with sqlite3.connect(self.path) as connection:
            rows = connection.execute(
                "SELECT trial_id,name,ordinal,status,error,parameters_json,"
                "metadata_json,session_count,turn_count FROM trials "
                "WHERE run_id=? ORDER BY ordinal",
                [run_id],
            ).fetchall()
        return tuple(TrialRecord(
            trial_id=str(row[0]),
            name=str(row[1]),
            ordinal=int(row[2]),
            status=str(row[3]),
            error=str(row[4]) if row[4] is not None else None,
            parameters=_json_object(row[5]),
            metadata=_json_object(row[6]),
            session_count=int(row[7]),
            turn_count=int(row[8]),
        ) for row in rows)

    def metric_windows(
        self,
        run_id: str,
        *,
        scope: str,
        scope_id: str,
    ) -> tuple[MetricWindowRecord, ...]:
        with sqlite3.connect(self.path) as connection:
            rows = connection.execute(
                "SELECT window,start_ns,end_ns,duration_s,availability,"
                "unavailable_reason FROM metric_windows "
                "WHERE run_id=? AND scope=? AND scope_id=? "
                "ORDER BY CASE window "
                "WHEN 'overall' THEN 0 WHEN 'last30s' THEN 1 "
                "WHEN 'drop_first_20pct' THEN 2 "
                "WHEN 'steady_occupancy' THEN 3 "
                "WHEN 'steady_strip_10pct' THEN 4 ELSE 5 END",
                [run_id, scope, scope_id],
            ).fetchall()
        return tuple(MetricWindowRecord(
            window=str(row[0]),
            start_ns=int(row[1]) if row[1] is not None else None,
            end_ns=int(row[2]) if row[2] is not None else None,
            duration_s=float(row[3]) if row[3] is not None else None,
            availability=str(row[4]),
            unavailable_reason=(
                str(row[5]) if row[5] is not None else None
            ),
        ) for row in rows)

    def metric_points(
        self,
        run_id: str,
        *,
        scope: str,
        scope_id: str,
        window: str,
        names: Collection[str] | None = None,
    ) -> Mapping[str, MetricRecord]:
        params: list[object] = [run_id, scope, scope_id, window]
        where = "run_id=? AND scope=? AND scope_id=? AND window=?"
        if names:
            ordered = tuple(sorted(set(names)))
            where += f" AND metric IN ({','.join('?' for _ in ordered)})"
            params.extend(ordered)
        with sqlite3.connect(self.path) as connection:
            rows = connection.execute(
                "SELECT metric,statistic,value,unit,formula_version,"
                "availability,unavailable_reason,source,valid_sample_count,"
                "expected_sample_count,missing_sample_count FROM metric_points "
                f"WHERE {where} ORDER BY metric,statistic",
                params,
            ).fetchall()
        result: dict[str, MetricRecord] = {}
        for row in rows:
            metric, statistic, value, unit, version = row[:5]
            availability, reason, source = row[5:8]
            if metric not in result:
                result[metric] = MetricRecord(
                    unit=str(unit),
                    formula_version=str(version),
                    availability="unavailable",
                    unavailable_reason=(
                        str(reason) if reason is not None else None
                    ),
                    source=str(source) if source is not None else None,
                    statistics={},
                    statistic_metadata={},
                )
            point = result[metric]
            point["statistics"][statistic] = value
            point["statistic_metadata"][statistic] = StatisticMetadata(
                availability=str(availability),
                unavailable_reason=(
                    str(reason) if reason is not None else None
                ),
                source=str(source) if source is not None else None,
                valid_sample_count=row[8],
                expected_sample_count=row[9],
                missing_sample_count=row[10],
            )
            if availability == "available":
                point["availability"] = "available"
                point["unavailable_reason"] = None
        return result

    def sweep_points(self, run_id: str) -> tuple[SweepPointRecord, ...]:
        trials = self.trials(run_id)
        ordered: dict[str, SweepPointRecord] = {}
        for trial in trials:
            parameters = trial["parameters"]
            point_id = parameters.get("sweep_point_id")
            if point_id and point_id not in ordered:
                concurrency = parameters.get("concurrency")
                if not isinstance(concurrency, int) or isinstance(concurrency, bool):
                    raise TypeError("sweep concurrency must be an integer")
                ordered[str(point_id)] = SweepPointRecord(
                    sweep_point_id=str(point_id),
                    concurrency=concurrency,
                )
        with sqlite3.connect(self.path) as connection:
            stored = {
                row[0]
                for row in connection.execute(
                    "SELECT DISTINCT scope_id FROM metric_points "
                    "WHERE run_id=? AND scope='sweep-point'",
                    [run_id],
                )
            }
        return tuple(value for key, value in ordered.items() if key in stored)


class _SQLiteBackend:
    def __init__(self, path: Path, run_row: tuple) -> None:
        self.path = path
        self.run_row = run_row
        self.connection: sqlite3.Connection
        self.pending = 0

    def open(self) -> None:
        self.connection = ResultDatabase(self.path).connect()
        self.connection.execute(
            "INSERT INTO runs VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            self.run_row,
        )
        self.connection.commit()

    def write_batch(self, items: list[object]) -> None:
        trials: list[tuple] = []
        sessions: list[tuple] = []
        turns: list[tuple] = []
        measurements: list[tuple] = []
        windows: list[tuple] = []
        points: list[tuple] = []
        for item in items:
            kind, payload = cast(tuple[str, Any], item)
            if kind == "trial":
                trials.append(payload)
            elif kind == "session":
                sessions.append(payload)
            elif kind == "turns":
                turns.extend(payload)
            elif kind == "measurements":
                measurements.extend(payload)
            elif kind == "windows":
                windows.extend(payload)
            elif kind == "points":
                points.extend(payload)
            self.pending += 1
        statements = (
            (trials, "INSERT OR REPLACE INTO trials VALUES "
             "(?,?,?,?,?,?,?,?,?,?,?,?,?,?)"),
            (sessions, "INSERT OR REPLACE INTO sessions VALUES "
             "(?,?,?,?,?,?,?,?,?,?)"),
            (turns, "INSERT OR REPLACE INTO turns VALUES "
             "(?,?,?,?,?,?,?,?,?,?,?,?,?)"),
            (measurements, "INSERT OR REPLACE INTO measurements VALUES "
             "(?,?,?,?,?)"),
            (windows, "INSERT OR REPLACE INTO metric_windows VALUES "
             "(?,?,?,?,?,?,?,?,?)"),
            (points, "INSERT OR REPLACE INTO metric_points VALUES "
             "(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)"),
        )
        for rows, statement in statements:
            if rows:
                self.connection.executemany(statement, rows)
        if self.pending >= 100:
            self.connection.commit()
            self.pending = 0

    def finalize(self, run_row: tuple) -> None:
        self.connection.execute(
            "UPDATE runs SET name=?,status=?,created_at=?,preparing_at=?,started_at=?,"
            "finished_at=?,error=?,counts_json=? WHERE run_id=?",
            (*run_row[1:], run_row[0]),
        )
        self.connection.commit()
        self.pending = 0

    def close(self) -> None:
        if self.connection is not None:
            if self.pending:
                self.connection.commit()
            self.connection.close()


class SQLiteResultSink:
    def __init__(self, path: Path, run: Run, ctx: StageContext) -> None:
        self.path = path
        self.run = run
        self.ctx = ctx
        self.backend = _SQLiteBackend(path, _run_row(run))
        scheduler = (
            ctx.run.config.get("pipeline", {})
            .get("scheduler", {})
            .get("settings", {})
        )
        values = scheduler.get("concurrencies")
        concurrency = (
            max(values)
            if isinstance(values, list) and values
            else int(scheduler.get("concurrency", 1))
        )
        self.writer = AsyncBatchWriter(
            self.backend,
            capacity=max(1024, 8 * concurrency),
            batch_size=100,
        )
        self.closed = False
        self.finalized = False

    def _submit(self, item: object) -> None:
        try:
            self.writer.submit(item)
        except BatchWriterOverloaded as exc:
            self.ctx.run.cancellation.cancel(str(exc))
            raise

    async def start(self) -> None:
        await self.writer.start()

    async def write_turn_batch(
        self,
        turns: Collection[ComputedTurnResult],
    ) -> None:
        rows = tuple(
            (
                turn.id,
                turn.session_id,
                turn.ordinal,
                turn.status,
                turn.started_at,
                turn.finished_at,
                turn.error,
                turn.estimated_input_tokens,
                turn.reference_output_tokens,
                _facts_json(turn.usage),
                _facts_json(turn.measurements),
                _facts_json(turn.metrics),
                _facts_json(turn.metadata),
            )
            for turn in turns
        )
        if rows:
            self._submit(("turns", rows))

    async def write_session(self, session: Session) -> None:
        self._submit(("session", (
            session.id,
            session.trial_id,
            session.ordinal,
            session.status,
            session.started_at,
            session.finished_at,
            session.error,
            _json(session.metadata),
            _json(session.metrics),
            len(session.turns),
        )))

    async def write_trial(self, trial: Trial) -> None:
        self._submit(("trial", (
            trial.id,
            trial.run_id,
            trial.name,
            trial.ordinal,
            trial.status,
            _json(trial.parameters),
            _json(trial.metadata),
            trial.started_at,
            trial.finished_at,
            trial.error,
            trial.session_count,
            trial.turn_count,
            trial.succeeded_turns,
            trial.failed_turns + trial.cancelled_turns,
        )))
        measurements = {
            "lifecycle": asdict(trial.measurements.lifecycle),
            "metric_counts": trial.measurements.metric_counts,
            "diagnostics": trial.measurements.diagnostics,
        }
        await self._write_measurements("trial", trial.id, measurements)
        windows = trial.measurements.metric_windows
        if windows:
            self._submit(("windows", [
                (
                    self.run.id,
                    "trial",
                    trial.id,
                    item.window,
                    item.start_ns,
                    item.end_ns,
                    item.duration_s,
                    item.availability,
                    item.unavailable_reason,
                )
                for item in windows
            ]))

    async def write_metric_points(
        self,
        points: Collection[MetricPoint],
    ) -> None:
        rows = [
            (
                self.run.id,
                point.scope,
                point.scope_id,
                point.window,
                point.metric,
                point.statistic,
                point.value,
                point.unit,
                point.formula_version,
                point.availability,
                point.unavailable_reason,
                point.source,
                point.valid_sample_count,
                point.expected_sample_count,
                point.missing_sample_count,
            )
            for point in points
        ]
        for start in range(0, len(rows), 100):
            self._submit(("points", rows[start:start + 100]))

    async def write_metrics(self, run: Run) -> None:
        await self._write_measurements(
            "run",
            run.id,
            {"lifecycle": asdict(run.measurements.lifecycle)},
        )

    async def finalize(self, run: Run) -> SQLiteResultReader:
        if not self.finalized:
            try:
                await self.write_metrics(run)
                await self.writer.call(self.backend.finalize, _run_row(run))
                self.finalized = True
                await self.ctx.run.events.emit(
                    SAVER_TRANSACTION_COMMITTED,
                    stage="saver",
                    data={"path": str(self.path)},
                )
            except BaseException:
                await self.ctx.run.events.emit(
                    SAVER_TRANSACTION_ROLLED_BACK,
                    stage="saver",
                    data={"path": str(self.path)},
                )
                raise
        return SQLiteResultReader(self.path)

    async def close(self) -> None:
        if not self.closed:
            await self.writer.close()
            self.closed = True

    async def _write_measurements(
        self,
        scope: str,
        scope_id: str,
        values: Mapping[str, object],
    ) -> None:
        rows = [
            (self.run.id, scope, scope_id, name, _json(value))
            for name, value in values.items()
        ]
        if rows:
            self._submit(("measurements", rows))


class SQLiteSaver:
    async def open(self, run: Run, ctx: StageContext) -> SQLiteResultSink:
        value = ctx.settings.get("path")
        if not value:
            raise ValueError("path is required")
        path = Path(str(value)).expanduser()
        if not path.is_absolute():
            path = ctx.base_dir / path
        await ctx.run.events.emit(
            SAVER_TRANSACTION_STARTED,
            stage="saver",
            data={"path": str(path)},
        )
        sink = SQLiteResultSink(path, run, ctx)
        await sink.start()
        run.artifacts["database"] = str(path)
        await ctx.run.events.emit(
            SAVER_ARTIFACT_CREATED,
            stage="saver",
            data={"kind": "database", "path": str(path)},
        )
        return sink


def _run_row(run: Run) -> tuple:
    return (
        run.id,
        run.name,
        run.status,
        run.created_at,
        run.preparing_at,
        run.started_at,
        run.finished_at,
        run.error,
        _json(run.counts),
    )


def _json(value) -> str:
    return json.dumps(
        value,
        ensure_ascii=True,
        separators=(",", ":"),
        default=_json_default,
    )


def _facts_json(value) -> str:
    _validate_fact_value(value)
    return _json(value)


def _json_default(value):
    if is_dataclass(value) and not isinstance(value, type):
        return asdict(value)
    raise TypeError(f"unsupported JSON value: {type(value).__name__}")


def _validate_fact_value(value, path: str = "fact") -> None:
    if is_dataclass(value) and not isinstance(value, type):
        _validate_fact_value(asdict(value), path)
        return
    if value is None or isinstance(value, (bool, int, float)):
        return
    if isinstance(value, str):
        if len(value) > 4096:
            raise ValueError(f"{path} string exceeds 4096 characters")
        return
    if isinstance(value, list):
        for index, item in enumerate(value):
            _validate_fact_value(item, f"{path}[{index}]")
        return
    if isinstance(value, dict):
        forbidden = {
            "messages", "request_messages", "response_messages", "body", "content",
        }
        overlap = forbidden.intersection(value)
        if overlap:
            raise ValueError(
                f"{path} contains body field: {sorted(overlap)[0]}"
            )
        for key, item in value.items():
            _validate_fact_value(item, f"{path}.{key}")
        return
    raise TypeError(f"{path} contains unsupported {type(value).__name__}")


def _json_object(value: str) -> dict[str, Any]:
    decoded = json.loads(value)
    if not isinstance(decoded, dict):
        raise TypeError("stored JSON value must be an object")
    return decoded


def register(registry: StageRegistry) -> None:
    registry.register(PluginSpec(
        "sqlite",
        "saver",
        SQLiteSaver,
        "Persist windowed Trial and sweep-point metrics",
    ))


__all__ = [
    "SQLiteResultReader",
    "SQLiteResultSink",
    "SQLiteSaver",
    "register",
]
