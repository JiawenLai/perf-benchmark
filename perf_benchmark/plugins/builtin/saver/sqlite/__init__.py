from __future__ import annotations

import logging
from pathlib import Path
import sqlite3
from typing import Any, Iterable

from perf_benchmark.core.lifecycle import (
    SAVER_ARTIFACT_CREATED,
    SAVER_TRANSACTION_COMMITTED,
    SAVER_TRANSACTION_ROLLED_BACK,
    SAVER_TRANSACTION_STARTED,
)
from perf_benchmark.core.models import Run
from perf_benchmark.pipeline.context import StageContext
from perf_benchmark.pipeline.registry import PluginSpec, StageRegistry
from perf_benchmark.plugins.builtin.saver.sqlite.schema import ResultDatabase

logger = logging.getLogger("perf_benchmark.saver.sqlite")


class SQLiteSaver:
    async def save(self, run: Run, ctx: StageContext) -> Run:
        value = ctx.settings.get("path")
        if not value:
            raise ValueError("path is required")
        path = Path(str(value)).expanduser()
        if not path.is_absolute():
            path = ctx.base_dir / path
        database = ResultDatabase(path)
        logger.info("SQLite save started run_id=%s path=%s", run.id, path)
        connection = database.connect()
        await ctx.run.events.emit(
            SAVER_TRANSACTION_STARTED,
            stage="saver",
            data={"path": str(path)},
        )
        try:
            self._insert_facts(connection, run)
            connection.executemany(
                "INSERT INTO metric_points(run_id, scope, scope_id, metric, statistic, "
                "value, unit, availability, unavailable_reason, source) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                self._metric_rows(run),
            )
            connection.commit()
        except Exception as exc:
            connection.rollback()
            await ctx.run.events.emit(
                SAVER_TRANSACTION_ROLLED_BACK,
                stage="saver",
                data={"path": str(path), "error": f"{type(exc).__name__}: {exc}"},
            )
            raise
        else:
            await ctx.run.events.emit(
                SAVER_TRANSACTION_COMMITTED,
                stage="saver",
                data={"path": str(path)},
            )
        finally:
            connection.close()
        run.artifacts["database"] = str(path)
        await ctx.run.events.emit(
            SAVER_ARTIFACT_CREATED,
            stage="saver",
            data={"kind": "database", "path": str(path)},
        )
        logger.info(
            "SQLite save completed run_id=%s trials=%d sessions=%d turns=%d",
            run.id,
            len(run.trials),
            len(run.sessions),
            len(run.turns),
        )
        return run

    @staticmethod
    def _insert_facts(connection: sqlite3.Connection, run: Run) -> None:
        connection.execute(
            "INSERT INTO runs VALUES (?, ?, ?, ?, ?, ?, ?)",
            (run.id, run.name, run.status, run.created_at, run.started_at, run.finished_at, run.error),
        )
        for trial in run.trials:
            connection.execute(
                "INSERT INTO trials VALUES (?, ?, ?, ?, ?, ?)",
                (trial.id, run.id, trial.status, trial.started_at, trial.finished_at, trial.error),
            )
            for session in trial.sessions:
                connection.execute(
                    "INSERT INTO sessions VALUES (?, ?, ?, ?, ?, ?)",
                    (
                        session.id,
                        trial.id,
                        session.status,
                        session.started_at,
                        session.finished_at,
                        session.error,
                    ),
                )
                for turn in session.turns:
                    connection.execute(
                        "INSERT INTO turns VALUES (?, ?, ?, ?, ?, ?, ?)",
                        (
                            turn.id,
                            session.id,
                            turn.status,
                            turn.started_at,
                            turn.finished_at,
                            turn.error,
                            turn.measurements.get("http_status"),
                        ),
                    )

    @classmethod
    def _metric_rows(cls, run: Run) -> Iterable[tuple[Any, ...]]:
        entities = [("run", run.id, run)]
        entities.extend(("trial", trial.id, trial) for trial in run.trials)
        entities.extend(("session", session.id, session) for session in run.sessions)
        entities.extend(("turn", turn.id, turn) for turn in run.turns)
        for scope, scope_id, entity in entities:
            for metric, point in entity.metrics.items():
                statistics = point.get("statistics", {})
                if not statistics:
                    statistics = {"value": None}
                for statistic, value in statistics.items():
                    yield (
                        run.id,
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


def register(registry: StageRegistry) -> None:
    registry.register(PluginSpec(
        name="sqlite",
        stage="saver",
        entrypoint=SQLiteSaver,
        version="1",
        description="Persist four-level execution facts and metric points to SQLite",
    ))


__all__ = ["SQLiteSaver", "register"]
