from __future__ import annotations

from perf_benchmark.pipeline.contracts.stages import SaverPlugin

import asyncio
from collections import defaultdict
from collections.abc import Collection, Mapping
from contextlib import closing
from dataclasses import fields, is_dataclass, replace
from functools import cache
import math
from itertools import islice
from pathlib import Path
import sqlite3
from typing import Any

import orjson

from perf_benchmark.core.lifecycle import (
    SAVER_ARTIFACT_CREATED,
    SAVER_TRANSACTION_COMMITTED,
    SAVER_TRANSACTION_ROLLED_BACK,
    SAVER_TRANSACTION_STARTED,
)
from perf_benchmark.core.models import (
    LifecycleMeasurements,
    MetricValue,
    RequestMeasurements,
    Run,
    Session,
    SessionMeasurements,
    Trial,
    TurnMeasurements,
)
from perf_benchmark.pipeline.async_writer import AsyncBatchWriter
from perf_benchmark.pipeline.context import StageContext
from perf_benchmark.pipeline.contracts.results import (
    ComputedTurnResult,
    ComputedSessionResult,
    ComputedResultBatch,
    ComputedAttemptResult,
    MetricPoint,
    MetricRecord,
    MetricWindowRecord,
    RunSummary,
    StatisticMetadata,
    SweepPointRecord,
    TrialRecord,
)
from perf_benchmark.plugins import register_plugin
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

    def _rows(self, query, params=()):
        with closing(sqlite3.connect(self.path)) as connection:
            connection.row_factory = sqlite3.Row
            return connection.execute(query, params).fetchall()

    def summary(self, run_id: str) -> RunSummary:
        rows = self._rows(
            """
            SELECT run_id, name, status, error,
              (SELECT count(*) FROM trials WHERE run_id=r.run_id) AS trial_count,
              (SELECT count(*) FROM sessions s JOIN trials t USING(trial_id)
               WHERE t.run_id=r.run_id) AS session_count,
              (SELECT count(*) FROM turns u JOIN sessions s USING(session_id)
               JOIN trials t USING(trial_id) WHERE t.run_id=r.run_id) AS turn_count,
              (SELECT count(*) FROM metric_points WHERE run_id=r.run_id) AS metric_count
            FROM runs r WHERE run_id=?
        """,
            [run_id],
        )
        if not rows:
            raise ValueError(f"run not found: {run_id}")
        return dict(rows[0])

    def trials(self, run_id: str) -> tuple[TrialRecord, ...]:
        rows = self._rows(
            """
            SELECT trial_id,name,ordinal,status,error,parameters_json AS parameters,
                   metadata_json AS metadata,session_count,turn_count FROM trials
            WHERE run_id=? ORDER BY ordinal
        """,
            [run_id],
        )
        return tuple(
            {
                **dict(row),
                "parameters": _json_object(row["parameters"]),
                "metadata": _json_object(row["metadata"]),
            }
            for row in rows
        )

    def run_ids(self) -> tuple[str, ...]:
        return tuple(row[0] for row in self._rows("SELECT run_id FROM runs ORDER BY rowid"))

    def turn_records(self, run_id: str) -> tuple[dict[str, object], ...]:
        rows = self._rows(
            "SELECT t.*,s.trial_id FROM turns t JOIN sessions s USING(session_id) "
            "JOIN trials r USING(trial_id) WHERE r.run_id=? ORDER BY r.ordinal,s.ordinal,t.ordinal",
            [run_id],
        )
        return tuple(
            {
                **{k: row[k] for k in row.keys() if not k.endswith("_json")},
                **{k[:-5]: _json_object(row[k]) for k in row.keys() if k.endswith("_json")},
            }
            for row in rows
        )

    def attempt_records(self, run_id):
        rows = self._rows(
            """
            SELECT a.* FROM attempts a JOIN sessions s USING(session_id)
            JOIN trials t USING(trial_id) WHERE t.run_id=?
            ORDER BY t.ordinal, s.ordinal, a.turn_id, a.attempt
        """,
            (run_id,),
        )
        return tuple(
            {
                **{k: row[k] for k in row.keys() if not k.endswith("_json")},
                **{k[:-5]: _json_object(row[k]) for k in row.keys() if k.endswith("_json")},
            }
            for row in rows
        )

    def metric_windows(
        self, run_id: str, *, scope: str, scope_id: str
    ) -> tuple[MetricWindowRecord, ...]:
        return tuple(
            map(
                dict,
                self._rows(
                    """
            SELECT window,start_ns,end_ns,duration_s,availability,unavailable_reason
            FROM metric_windows WHERE run_id=? AND scope=? AND scope_id=?
            ORDER BY CASE window WHEN 'overall' THEN 0 WHEN 'last30s' THEN 1
              WHEN 'drop_first_20pct' THEN 2 WHEN 'steady_occupancy' THEN 3
              WHEN 'steady_strip_10pct' THEN 4 ELSE 5 END, window
        """,
                    [run_id, scope, scope_id],
                ),
            )
        )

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
        rows = self._rows(
            "SELECT metric,statistic,value,unit,formula_version,"
            "availability,unavailable_reason,source,valid_sample_count,"
            "expected_sample_count,missing_sample_count FROM metric_points "
            f"WHERE {where} ORDER BY metric,statistic",
            params,
        )
        result: dict[str, MetricRecord] = {}
        for row in rows:
            metric, statistic, value, unit, version = row[:5]
            availability, reason, source = row[5:8]
            if metric not in result:
                result[metric] = MetricRecord(
                    unit=str(unit),
                    formula_version=str(version),
                    availability="unavailable",
                    unavailable_reason=(str(reason) if reason is not None else None),
                    source=str(source) if source is not None else None,
                    statistics={},
                    statistic_metadata={},
                )
            point = result[metric]
            point["statistics"][statistic] = value
            point["statistic_metadata"][statistic] = StatisticMetadata(
                availability=str(availability),
                unavailable_reason=(str(reason) if reason is not None else None),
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
                concurrency = parameters.get("max_concurrency")
                if not isinstance(concurrency, int) or isinstance(concurrency, bool):
                    raise TypeError("sweep max_concurrency must be an integer")
                ordered[str(point_id)] = SweepPointRecord(
                    sweep_point_id=str(point_id),
                    max_concurrency=concurrency,
                )
        stored = {
            row[0]
            for row in self._rows(
                "SELECT DISTINCT scope_id FROM metric_points WHERE run_id=? AND scope='sweep-point'",
                [run_id],
            )
        }

        return tuple(value for key, value in ordered.items() if key in stored)


class _SQLiteBackend:
    def __init__(self, path: Path, run_row: tuple) -> None:
        self.path, self.run_row = path, run_row
        self.connection: sqlite3.Connection | None = None

    def open(self) -> None:
        self.connection = ResultDatabase(self.path).connect()
        self.connection.execute(
            "INSERT INTO runs VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)", _encode_row(self.run_row)
        )
        self.connection.commit()
        self.statements = {}
        for kind, table in (
            ("trial", "trials"),
            ("session", "sessions"),
            ("turn", "turns"),
            ("attempt", "attempts"),
            ("measurement", "measurements"),
            ("window", "metric_windows"),
            ("point", "metric_points"),
        ):
            columns = self.connection.execute(f"PRAGMA table_info({table})").fetchall()
            placeholders = ",".join("?" for _ in columns)
            primary = ",".join(column[1] for column in columns if column[5])
            updates = ",".join(
                f"{column[1]}=excluded.{column[1]}" for column in columns if not column[5]
            )
            # REPLACE deletes parent rows and scans their already-persisted children.
            self.statements[kind] = (
                f"INSERT INTO {table} VALUES ({placeholders}) "
                f"ON CONFLICT({primary}) DO UPDATE SET {updates}"
            )

    def write_batch(self, items: list[object]) -> None:
        rows: dict[str, list[tuple]] = defaultdict(list)
        for kind, payload in items:
            if isinstance(payload, MetricPoint):
                payload = (
                    self.run_row[0],
                    *(getattr(payload, name) for name in _field_names(type(payload))),
                )
            if isinstance(
                payload, (ComputedTurnResult, ComputedSessionResult, ComputedAttemptResult)
            ):
                payload = tuple(getattr(payload, name) for name in _field_names(type(payload)))
            rows[kind].append(_encode_row(payload))
        assert self.connection is not None
        with self.connection:
            for kind, statement in self.statements.items():
                if rows[kind]:
                    self.connection.executemany(statement, rows[kind])

    def finalize(self, run_row: tuple) -> None:
        assert self.connection is not None
        with self.connection:
            self.connection.execute(
                "UPDATE runs SET name=?,status=?,created_at=?,preparing_at=?,started_at=?,"
                "finished_at=?,error=?,counts_json=? WHERE run_id=?",
                _encode_row((*run_row[1:], run_row[0])),
            )

    def close(self) -> None:
        if self.connection is not None:
            self.connection.close()


class SQLiteResultSink:
    def __init__(self, path: Path, run: Run, ctx: StageContext) -> None:
        self.path, self.run, self.ctx = path, run, ctx
        self.backend = _SQLiteBackend(path, _run_row(run))
        self.writer = AsyncBatchWriter(self.backend, on_error=ctx.cancellation.cancel)

    async def start(self) -> None:
        await self.writer.start()

    async def write_results(self, batch: ComputedResultBatch) -> None:
        self.writer.submit_many(
            [("turn", turn) for turn in batch.turns]
            + [("session", session) for session in batch.sessions]
            + [("attempt", attempt) for attempt in batch.attempts]
        )

    async def write_session(self, session: Session) -> None:
        self.writer.submit(("session", ComputedSessionResult.snapshot(session)))

    async def write_trial(self, trial: Trial) -> None:
        self.writer.submit(
            (
                "trial",
                (
                    trial.id,
                    trial.run_id,
                    trial.name,
                    trial.ordinal,
                    trial.status,
                    dict(trial.parameters),
                    dict(trial.metadata),
                    trial.started_at,
                    trial.finished_at,
                    trial.error,
                    trial.session_count,
                    trial.turn_count,
                    trial.succeeded_turns,
                    trial.failed_turns + trial.cancelled_turns,
                ),
            )
        )
        await self._write_measurements(
            "trial",
            trial.id,
            {
                "lifecycle": replace(trial.measurements.lifecycle),
                "metric_counts": dict(trial.measurements.metric_counts),
                "diagnostics": dict(trial.measurements.diagnostics),
            },
        )
        self.writer.submit_many(
            [
                (
                    "window",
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
                    ),
                )
                for item in trial.measurements.metric_windows
            ]
        )

    async def write_metric_points(self, points: Collection[MetricPoint]) -> None:
        # Summaries can exceed queue capacity and are outside request measurement.
        source = iter(points)
        while batch := tuple(islice(source, 100)):
            self.writer.submit_many([("point", point) for point in batch])
            await self.writer.flush()

    async def write_metrics(self, run: Run) -> None:
        await self._write_measurements(
            "run", run.id, {"lifecycle": replace(run.measurements.lifecycle)}
        )

    async def flush(self) -> None:
        await self.writer.flush()

    async def finalize(self, run: Run) -> SQLiteResultReader:
        try:
            await self.write_metrics(run)
            await self.writer.call(self.backend.finalize, _run_row(run))
            await self.ctx.events.emit(
                SAVER_TRANSACTION_COMMITTED, stage="saver", data={"path": str(self.path)}
            )
        except BaseException:
            await self.ctx.events.emit(
                SAVER_TRANSACTION_ROLLED_BACK, stage="saver", data={"path": str(self.path)}
            )
            raise
        return await asyncio.to_thread(SQLiteResultReader, self.path)

    async def close(self) -> None:
        await self.writer.close()

    async def _write_measurements(
        self,
        scope: str,
        scope_id: str,
        values: Mapping[str, object],
    ) -> None:
        self.writer.submit_many(
            [
                ("measurement", (self.run.id, scope, scope_id, name, value))
                for name, value in values.items()
            ]
        )


@register_plugin(
    stage="saver",
    name="sqlite",
    description="Persist windowed Trial and sweep-point metrics",
)
class SQLiteSaver(SaverPlugin):
    async def open(self, run: Run, ctx: StageContext) -> SQLiteResultSink:
        value = ctx.settings.get("path")
        if not value:
            raise ValueError("path is required")
        path = Path(str(value)).expanduser()
        if not path.is_absolute():
            path = ctx.base_dir / path
        await ctx.events.emit(
            SAVER_TRANSACTION_STARTED,
            stage="saver",
            data={"path": str(path)},
        )
        sink = SQLiteResultSink(path, run, ctx)
        await sink.start()
        run.artifacts["database"] = str(path)
        await ctx.events.emit(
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
        dict(run.counts),
    )


def _encode_row(row: tuple) -> tuple:
    values = []
    for value in row:
        _validate_fact_value(value)
        if isinstance(value, (dict, list)) or is_dataclass(value):
            value = orjson.dumps(value).decode()
        values.append(value)
    return tuple(values)


_RESULT_VALUES = (
    LifecycleMeasurements, RequestMeasurements, SessionMeasurements, TurnMeasurements, MetricValue,
)
_FORBIDDEN_FIELDS = frozenset(
    {
        "messages",
        "request_messages",
        "response_messages",
        "body",
        "content",
        "authorization",
        "api_key",
        "access_token",
        "api-key",
        "x-api-key",
    }
)


@cache
def _field_names(kind):
    return tuple(item.name for item in fields(kind))


def _validate_fact_value(value) -> None:
    if value is None or isinstance(value, (bool, int)):
        return
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError("fact contains a non-finite number")
        return
    if isinstance(value, str):
        if len(value) > 4096:
            raise ValueError("fact string exceeds 4096 characters")
        return
    if isinstance(value, list):
        for item in value:
            _validate_fact_value(item)
        return
    if isinstance(value, dict):
        overlap = _FORBIDDEN_FIELDS.intersection(str(key).lower() for key in value)
        if overlap:
            raise ValueError(f"fact contains body field or credential: {sorted(overlap)[0]}")
        for key, item in value.items():
            if not isinstance(key, str):
                raise TypeError("fact keys must be strings")
            _validate_fact_value(item)
        return
    if type(value) in _RESULT_VALUES:
        for name in _field_names(type(value)):
            _validate_fact_value(getattr(value, name))
        return
    raise TypeError(f"fact contains unsupported {type(value).__name__}")


def _json_object(value: str) -> dict[str, Any]:
    decoded = orjson.loads(value)
    if not isinstance(decoded, dict):
        raise TypeError("stored JSON value must be an object")
    return decoded


__all__ = [
    "SQLiteResultReader",
    "SQLiteResultSink",
    "SQLiteSaver",
]
