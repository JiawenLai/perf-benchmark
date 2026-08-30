from __future__ import annotations

from collections.abc import Collection, Iterable, Mapping
import json
from pathlib import Path
import sqlite3
from typing import Any

from perf_benchmark.core.lifecycle import (
    SAVER_ARTIFACT_CREATED,
    SAVER_TRANSACTION_COMMITTED,
    SAVER_TRANSACTION_ROLLED_BACK,
    SAVER_TRANSACTION_STARTED,
)
from perf_benchmark.core.models import Run, Session, Trial, Turn
from perf_benchmark.pipeline.async_writer import AsyncBatchWriter
from perf_benchmark.pipeline.context import StageContext
from perf_benchmark.pipeline.registry import PluginSpec, StageRegistry
from perf_benchmark.plugins.builtin.saver.sqlite.schema import ResultDatabase


def _json(value: Any) -> str:
    return json.dumps(
        value,
        ensure_ascii=False,
        separators=(",", ":"),
        default=str,
    )


class SQLiteResultReader:
    def __init__(self, path: Path) -> None:
        self.path = path

    @property
    def location(self) -> str:
        return str(self.path)

    def summary(self, run_id: str) -> Mapping[str, object]:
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

    def metric_points(
        self,
        run_id: str,
        names: Collection[str] | None = None,
    ) -> Mapping[str, Mapping[str, object]]:
        params: list[object] = [run_id]
        where = "run_id=?"
        if names:
            ordered = tuple(sorted(set(names)))
            where += f" AND metric IN ({','.join('?' for _ in ordered)})"
            params.extend(ordered)
        with sqlite3.connect(self.path) as connection:
            rows = connection.execute(
                "SELECT metric,statistic,value,unit,availability,"
                "unavailable_reason,source FROM metric_points "
                f"WHERE {where} ORDER BY metric,statistic",
                params,
            ).fetchall()
        result: dict[str, dict[str, object]] = {}
        for metric, statistic, value, unit, availability, reason, source in rows:
            point = result.setdefault(metric, {
                "unit": unit,
                "availability": availability,
                "unavailable_reason": reason,
                "source": source,
                "statistics": {},
            })
            point["statistics"][statistic] = value
        return result


class _SQLiteBackend:
    def __init__(self, path: Path, run_row: tuple) -> None:
        self.path = path
        self.run_row = run_row
        self.connection = None
        self.pending = 0

    def open(self) -> None:
        self.connection = ResultDatabase(self.path).connect()
        self.connection.execute(
            "INSERT INTO runs VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            self.run_row,
        )

    def write_batch(self, items: list[object]) -> None:
        for kind, payload in items:
            if kind == "trial":
                self.connection.execute(
                    "INSERT INTO trials VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?) "
                    "ON CONFLICT(trial_id) DO UPDATE SET "
                    "status=excluded.status, started_at=excluded.started_at, "
                    "finished_at=excluded.finished_at, error=excluded.error, "
                    "session_count=excluded.session_count, "
                    "turn_count=excluded.turn_count",
                    payload,
                )
            elif kind == "session":
                row, metrics, measurements = payload
                self.connection.execute(
                    "INSERT INTO sessions VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?) "
                    "ON CONFLICT(session_id) DO UPDATE SET "
                    "status=excluded.status, started_at=excluded.started_at, "
                    "finished_at=excluded.finished_at, error=excluded.error, "
                    "metadata_json=excluded.metadata_json, "
                    "metrics_json=excluded.metrics_json",
                    row,
                )
                self._replace_metrics("session", row[0], metrics)
                self._replace_measurements(
                    "session", row[0], measurements
                )
            elif kind == "turn":
                row, metrics, measurements = payload
                self.connection.execute(
                    "INSERT INTO turns VALUES "
                    "(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
                    "ON CONFLICT(turn_id) DO UPDATE SET "
                    "status=excluded.status, started_at=excluded.started_at, "
                    "finished_at=excluded.finished_at, error=excluded.error, "
                    "response_json=excluded.response_json, "
                    "usage_json=excluded.usage_json, "
                    "measurements_json=excluded.measurements_json, "
                    "metrics_json=excluded.metrics_json",
                    row,
                )
                self._replace_metrics("turn", row[0], metrics)
                self._replace_measurements("turn", row[0], measurements)
            elif kind == "run":
                row, metrics, measurements = payload
                self.connection.execute(
                    "UPDATE runs SET status=?, started_at=?, finished_at=?, "
                    "error=?, counts_json=? WHERE run_id=?",
                    row,
                )
                self._replace_metrics("run", row[-1], metrics)
                self._replace_measurements(
                    "run", row[-1], measurements
                )
            self.pending += 1
        if self.pending >= 100:
            self.connection.commit()
            self.pending = 0

    def commit(self) -> None:
        self.connection.commit()
        self.pending = 0

    def rollback(self) -> None:
        self.connection.rollback()
        self.pending = 0

    def close(self) -> None:
        if self.connection is not None:
            if self.pending:
                self.connection.commit()
            self.connection.close()

    def _replace_measurements(
        self,
        scope: str,
        scope_id: str,
        rows: list[tuple],
    ) -> None:
        self.connection.executemany(
            "INSERT OR REPLACE INTO measurements VALUES (?, ?, ?, ?, ?)",
            rows,
        )

    def _replace_metrics(
        self,
        scope: str,
        scope_id: str,
        rows: list[tuple],
    ) -> None:
        self.connection.execute(
            "DELETE FROM metric_points "
            "WHERE run_id=? AND scope=? AND scope_id=?",
            [self.run_row[0], scope, scope_id],
        )
        self.connection.executemany(
            "INSERT INTO metric_points VALUES "
            "(?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            rows,
        )


class SQLiteResultSink:
    def __init__(self, path: Path, run: Run, ctx: StageContext) -> None:
        self.path = path
        self.run = run
        self.ctx = ctx
        run_row = (
            run.id,
            run.name,
            run.status,
            run.created_at,
            run.started_at,
            run.finished_at,
            run.error,
            _json(run.counts),
        )
        self.backend = _SQLiteBackend(path, run_row)
        scheduler = ctx.run.config.get("pipeline", {}).get(
            "scheduler", {}
        )
        concurrency = int(
            scheduler.get("settings", {}).get("concurrency", 1)
        )
        self.writer = AsyncBatchWriter(
            self.backend,
            capacity=max(100, 4 * concurrency),
            batch_size=100,
        )
        self.closed = False

    async def start(self) -> None:
        await self.writer.start()

    async def write_trial(self, trial: Trial) -> None:
        await self.writer.submit((
            "trial",
            (
                trial.id,
                self.run.id,
                trial.ordinal,
                trial.status,
                trial.started_at,
                trial.finished_at,
                trial.error,
                trial.session_count,
                trial.turn_count,
            ),
        ))

    async def write_session(self, session: Session) -> None:
        await self.writer.submit((
            "session",
            (
                (
                    session.id,
                    session.trial_id,
                    session.ordinal,
                    session.status,
                    session.started_at,
                    session.finished_at,
                    session.error,
                    _json(session.metadata),
                    _json(session.metrics),
                ),
                self._metric_rows(
                    "session", session.id, session.metrics
                ),
                self._measurement_rows(
                    "session", session.id, session.measurements
                ),
            ),
        ))

    async def write_turn(self, turn: Turn) -> None:
        await self.writer.submit((
            "turn",
            (
                (
                    turn.id,
                    turn.session_id,
                    turn.ordinal,
                    turn.status,
                    turn.started_at,
                    turn.finished_at,
                    turn.error,
                    _json(turn.request_messages),
                    _json(turn.response_messages),
                    turn.reference_output,
                    turn.estimated_input_tokens,
                    turn.reference_output_tokens,
                    _json(turn.usage),
                    _json(turn.measurements),
                    _json(turn.metrics),
                ),
                self._metric_rows("turn", turn.id, turn.metrics),
                self._measurement_rows(
                    "turn", turn.id, turn.measurements
                ),
            ),
        ))

    async def write_metrics(self, run: Run) -> None:
        await self.writer.submit((
            "run",
            (
                (
                    run.status,
                    run.started_at,
                    run.finished_at,
                    run.error,
                    _json(run.counts),
                    run.id,
                ),
                self._metric_rows("run", run.id, run.metrics),
                self._measurement_rows(
                    "run", run.id, run.measurements
                ),
            ),
        ))

    async def finalize(self, run: Run) -> SQLiteResultReader:
        try:
            await self.write_metrics(run)
            await self.writer.call(self.backend.commit)
            await self.ctx.run.events.emit(
                SAVER_TRANSACTION_COMMITTED,
                stage="saver",
                data={"path": str(self.path)},
            )
        except Exception as exc:
            try:
                await self.writer.call(self.backend.rollback)
            finally:
                await self.ctx.run.events.emit(
                    SAVER_TRANSACTION_ROLLED_BACK,
                    stage="saver",
                    data={
                        "path": str(self.path),
                        "error": f"{type(exc).__name__}: {exc}",
                    },
                )
            raise
        return SQLiteResultReader(self.path)

    async def close(self) -> None:
        if not self.closed:
            await self.writer.close()
            self.closed = True

    def _measurement_rows(
        self,
        scope: str,
        scope_id: str,
        values: dict,
    ) -> list[tuple]:
        return [
            (
                self.run.id,
                scope,
                scope_id,
                name,
                _json(value),
            )
            for name, value in values.items()
        ]

    def _metric_rows(
        self,
        scope: str,
        scope_id: str,
        metrics: dict,
    ) -> list[tuple]:
        return list(self._points(scope, scope_id, metrics))

    def _points(
        self,
        scope: str,
        scope_id: str,
        metrics: dict,
    ) -> Iterable[tuple]:
        for metric, point in metrics.items():
            statistics = point.get("statistics", {}) or {"value": None}
            for statistic, value in statistics.items():
                yield (
                    self.run.id,
                    scope,
                    scope_id,
                    metric,
                    statistic,
                    value,
                    str(point.get("unit", "")),
                    str(point.get("availability", "unavailable")),
                    point.get("unavailable_reason"),
                    point.get("source"),
                )


class SQLiteSaver:
    async def open(
        self,
        run: Run,
        ctx: StageContext,
    ) -> SQLiteResultSink:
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


def register(registry: StageRegistry) -> None:
    registry.register(PluginSpec(
        "sqlite",
        "saver",
        SQLiteSaver,
        "3",
        "Asynchronously persist streaming benchmark results",
    ))


__all__ = [
    "SQLiteResultReader",
    "SQLiteResultSink",
    "SQLiteSaver",
    "register",
]
