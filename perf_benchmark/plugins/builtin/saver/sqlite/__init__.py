from __future__ import annotations

import json
from pathlib import Path
import sqlite3
from typing import Any, Iterable

from perf_benchmark.core.lifecycle import (
    SAVER_ARTIFACT_CREATED, SAVER_TRANSACTION_COMMITTED,
    SAVER_TRANSACTION_ROLLED_BACK, SAVER_TRANSACTION_STARTED,
)
from perf_benchmark.core.models import Run, Session, Trial, Turn
from perf_benchmark.pipeline.context import StageContext
from perf_benchmark.pipeline.registry import PluginSpec, StageRegistry
from perf_benchmark.plugins.builtin.saver.sqlite.schema import ResultDatabase


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), default=str)


class SQLiteResultReader:
    def __init__(self, path: Path) -> None:
        self.path = path

    def count(self, scope: str, run_id: str) -> int:
        queries = {
            "run": "SELECT count(*) FROM runs WHERE run_id=?",
            "trial": "SELECT count(*) FROM trials WHERE run_id=?",
            "session": "SELECT count(*) FROM sessions s JOIN trials t USING(trial_id) WHERE t.run_id=?",
            "turn": (
                "SELECT count(*) FROM turns u JOIN sessions s USING(session_id) "
                "JOIN trials t USING(trial_id) WHERE t.run_id=?"
            ),
            "metric": "SELECT count(*) FROM metric_points WHERE run_id=?",
        }
        if scope not in queries:
            raise ValueError(f"unknown result scope: {scope}")
        with sqlite3.connect(self.path) as connection:
            return int(connection.execute(queries[scope], [run_id]).fetchone()[0])


class SQLiteResultSink:
    def __init__(self, path: Path, run: Run, ctx: StageContext) -> None:
        self.path = path
        self.run = run
        self.ctx = ctx
        self.connection = ResultDatabase(path).connect()
        self.pending = 0
        self.closed = False
        self.connection.execute(
            "INSERT INTO runs VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            [run.id, run.name, run.status, run.created_at, run.started_at,
             run.finished_at, run.error, _json(run.counts)],
        )

    async def write_trial(self, trial: Trial) -> None:
        self.connection.execute(
            "INSERT INTO trials VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?) "
            "ON CONFLICT(trial_id) DO UPDATE SET status=excluded.status, "
            "started_at=excluded.started_at, finished_at=excluded.finished_at, "
            "error=excluded.error, session_count=excluded.session_count, turn_count=excluded.turn_count",
            [trial.id, self.run.id, trial.ordinal, trial.status, trial.started_at,
             trial.finished_at, trial.error, trial.session_count, trial.turn_count],
        )
        self._tick()

    async def write_session(self, session: Session) -> None:
        self.connection.execute(
            "INSERT INTO sessions VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?) "
            "ON CONFLICT(session_id) DO UPDATE SET status=excluded.status, "
            "started_at=excluded.started_at, finished_at=excluded.finished_at, "
            "error=excluded.error, metadata_json=excluded.metadata_json, metrics_json=excluded.metrics_json",
            [session.id, session.trial_id, session.ordinal, session.status,
             session.started_at, session.finished_at, session.error,
             _json(session.metadata), _json(session.metrics)],
        )
        self._metric_rows("session", session.id, session.metrics)
        self._measurement_rows("session", session.id, session.measurements)
        self._tick()

    async def write_turn(self, turn: Turn) -> None:
        self.connection.execute(
            "INSERT INTO turns VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
            "ON CONFLICT(turn_id) DO UPDATE SET status=excluded.status, "
            "started_at=excluded.started_at, finished_at=excluded.finished_at, "
            "error=excluded.error, response_json=excluded.response_json, "
            "usage_json=excluded.usage_json, measurements_json=excluded.measurements_json, "
            "metrics_json=excluded.metrics_json",
            [turn.id, turn.session_id, turn.ordinal, turn.status, turn.started_at,
             turn.finished_at, turn.error, _json(turn.request_messages),
             _json(turn.response_messages), turn.reference_output,
             turn.estimated_input_tokens, turn.reference_output_tokens,
             _json(turn.usage), _json(turn.measurements), _json(turn.metrics)],
        )
        self._metric_rows("turn", turn.id, turn.metrics)
        self._measurement_rows("turn", turn.id, turn.measurements)
        self._tick()

    async def write_metrics(self, run: Run) -> None:
        self.connection.execute(
            "UPDATE runs SET status=?, started_at=?, finished_at=?, error=?, counts_json=? "
            "WHERE run_id=?",
            [run.status, run.started_at, run.finished_at, run.error, _json(run.counts), run.id],
        )
        self._metric_rows("run", run.id, run.metrics)
        self._measurement_rows("run", run.id, run.measurements)

    async def finalize(self, run: Run) -> SQLiteResultReader:
        try:
            await self.write_metrics(run)
            self.connection.commit()
            self.pending = 0
            await self.ctx.run.events.emit(
                SAVER_TRANSACTION_COMMITTED, stage="saver", data={"path": str(self.path)}
            )
        except Exception as exc:
            self.connection.rollback()
            await self.ctx.run.events.emit(
                SAVER_TRANSACTION_ROLLED_BACK, stage="saver",
                data={"path": str(self.path), "error": f"{type(exc).__name__}: {exc}"},
            )
            raise
        return SQLiteResultReader(self.path)

    async def close(self) -> None:
        if not self.closed:
            if self.pending:
                self.connection.commit()
            self.connection.close()
            self.closed = True

    def _tick(self) -> None:
        self.pending += 1
        if self.pending >= 100:
            self.connection.commit()
            self.pending = 0

    def _measurement_rows(self, scope: str, scope_id: str, values: dict) -> None:
        self.connection.executemany(
            "INSERT OR REPLACE INTO measurements VALUES (?, ?, ?, ?, ?)",
            [(self.run.id, scope, scope_id, name, _json(value)) for name, value in values.items()],
        )

    def _metric_rows(self, scope: str, scope_id: str, metrics: dict) -> None:
        self.connection.execute(
            "DELETE FROM metric_points WHERE run_id=? AND scope=? AND scope_id=?",
            [self.run.id, scope, scope_id],
        )
        self.connection.executemany(
            "INSERT INTO metric_points VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            list(self._points(scope, scope_id, metrics)),
        )

    def _points(self, scope: str, scope_id: str, metrics: dict) -> Iterable[tuple]:
        for metric, point in metrics.items():
            statistics = point.get("statistics", {}) or {"value": None}
            for statistic, value in statistics.items():
                yield (
                    self.run.id, scope, scope_id, metric, statistic, value,
                    str(point.get("unit", "")), str(point.get("availability", "unavailable")),
                    point.get("unavailable_reason"), point.get("source"),
                )


class SQLiteSaver:
    async def open(self, run: Run, ctx: StageContext) -> SQLiteResultSink:
        value = ctx.settings.get("path")
        if not value:
            raise ValueError("path is required")
        path = Path(str(value)).expanduser()
        if not path.is_absolute():
            path = ctx.base_dir / path
        await ctx.run.events.emit(
            SAVER_TRANSACTION_STARTED, stage="saver", data={"path": str(path)}
        )
        sink = SQLiteResultSink(path, run, ctx)
        run.artifacts["database"] = str(path)
        await ctx.run.events.emit(
            SAVER_ARTIFACT_CREATED, stage="saver",
            data={"kind": "database", "path": str(path)},
        )
        return sink


def register(registry: StageRegistry) -> None:
    registry.register(PluginSpec(
        "sqlite", "saver", SQLiteSaver, "2",
        "Incrementally persist streaming benchmark results",
    ))


__all__ = ["SQLiteResultReader", "SQLiteResultSink", "SQLiteSaver", "register"]
