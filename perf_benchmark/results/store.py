from __future__ import annotations

import asyncio
import json
import math
import sqlite3
from dataclasses import asdict, dataclass
from pathlib import Path

from perf_benchmark.core.events import EventEnvelope, RequestCompleted, RequestFailed
from perf_benchmark.core.runtime import RequestResult
from perf_benchmark.results.formulas import FORMULA_VERSION, request_metric_samples


SCHEMA = """
CREATE TABLE IF NOT EXISTS schema_info (
  version INTEGER PRIMARY KEY,
  applied_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
INSERT OR IGNORE INTO schema_info(version) VALUES (1);
CREATE TABLE IF NOT EXISTS runs (
  run_id TEXT PRIMARY KEY,
  status TEXT NOT NULL,
  effective_config_json TEXT NOT NULL,
  manifest_json TEXT NOT NULL,
  started_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
  completed_at TEXT,
  error TEXT
);
CREATE TABLE IF NOT EXISTS trials (
  trial_id TEXT PRIMARY KEY,
  run_id TEXT NOT NULL,
  status TEXT NOT NULL,
  workload_kind TEXT NOT NULL,
  workload_config_json TEXT NOT NULL,
  summary_json TEXT,
  started_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
  completed_at TEXT,
  error TEXT
);
CREATE TABLE IF NOT EXISTS request_results (
  request_id TEXT PRIMARY KEY,
  attempt_id TEXT NOT NULL,
  trial_id TEXT NOT NULL,
  source_request_id TEXT NOT NULL,
  session_id TEXT,
  turn_id TEXT,
  outcome TEXT NOT NULL,
  scheduled_ns INTEGER NOT NULL,
  started_ns INTEGER NOT NULL,
  first_output_ns INTEGER,
  completed_ns INTEGER NOT NULL,
  token_offsets_json TEXT NOT NULL,
  prompt_tokens INTEGER,
  completion_tokens INTEGER,
  cached_tokens INTEGER,
  http_status INTEGER,
  error_code TEXT,
  error_message TEXT
);
CREATE TABLE IF NOT EXISTS metric_samples (
  trial_id TEXT NOT NULL,
  request_id TEXT NOT NULL,
  metric TEXT NOT NULL,
  value REAL NOT NULL,
  formula_version TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_metric_distribution
  ON metric_samples(trial_id, metric, value);
"""


@dataclass(frozen=True, slots=True)
class MetricDistribution:
    count: int
    mean: float | None
    minimum: float | None
    maximum: float | None
    p50: float | None
    p90: float | None
    p95: float | None
    p99: float | None


@dataclass(frozen=True, slots=True)
class TrialSummary:
    total: int
    succeeded: int
    failed: int
    request_throughput: float
    output_token_throughput: float
    mean_input_tokens: float | None
    mean_output_tokens: float | None
    ttft: MetricDistribution
    e2e: MetricDistribution
    tpot: MetricDistribution
    itl: MetricDistribution
    decode_throughput: MetricDistribution


class SqliteResultStore:
    def __init__(
        self,
        path: str | Path,
        *,
        batch_size: int = 200,
        flush_interval_s: float = 0.2,
        queue_size: int = 1000,
    ) -> None:
        if batch_size <= 0 or flush_interval_s <= 0 or queue_size <= 0:
            raise ValueError("store batch, interval and queue limits must be positive")
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.batch_size = batch_size
        self.flush_interval_s = flush_interval_s
        self.queue: asyncio.Queue[RequestResult | None] = asyncio.Queue(queue_size)
        self.worker: asyncio.Task | None = None
        with self._connect() as connection:
            connection.executescript(SCHEMA)

    def begin_run(self, run_id: str, *, effective_config: dict, manifest: dict) -> None:
        with self._connect() as connection:
            connection.execute(
                "INSERT INTO runs(run_id, status, effective_config_json, manifest_json) "
                "VALUES (?, 'running', ?, ?)",
                (run_id, _json(effective_config), _json(manifest)),
            )

    def begin_trial(
        self,
        trial_id: str,
        run_id: str,
        *,
        workload_kind: str,
        config: dict,
    ) -> None:
        with self._connect() as connection:
            connection.execute(
                "INSERT INTO trials(trial_id, run_id, status, workload_kind, workload_config_json) "
                "VALUES (?, ?, 'running', ?, ?)",
                (trial_id, run_id, workload_kind, _json(config)),
            )

    def complete_run(self, run_id: str) -> None:
        with self._connect() as connection:
            connection.execute(
                "UPDATE runs SET status='completed', completed_at=CURRENT_TIMESTAMP "
                "WHERE run_id=?",
                (run_id,),
            )

    def fail_run(self, run_id: str, error: BaseException) -> None:
        with self._connect() as connection:
            connection.execute(
                "UPDATE runs SET status='failed', completed_at=CURRENT_TIMESTAMP, error=? "
                "WHERE run_id=?",
                (str(error), run_id),
            )

    def fail_trial(self, trial_id: str, error: BaseException) -> None:
        with self._connect() as connection:
            connection.execute(
                "UPDATE trials SET status='failed', completed_at=CURRENT_TIMESTAMP, error=? "
                "WHERE trial_id=?",
                (str(error), trial_id),
            )

    async def start(self) -> None:
        if self.worker is not None:
            raise RuntimeError("result store already started")
        self.worker = asyncio.create_task(self._writer())

    async def handle_event(self, event: EventEnvelope) -> None:
        if self.worker is None:
            raise RuntimeError("result store is not started")
        if isinstance(event.payload, (RequestCompleted, RequestFailed)):
            await self.queue.put(event.payload.result)

    async def close(self) -> None:
        if self.worker is None:
            return
        await self.queue.put(None)
        await self.worker
        self.worker = None

    def finalize_trial(self, trial_id: str, *, duration_ns: int) -> TrialSummary:
        if duration_ns <= 0:
            raise ValueError("duration_ns must be positive")
        with self._connect() as connection:
            total, succeeded = connection.execute(
                "SELECT COUNT(*), SUM(outcome = 'success') FROM request_results WHERE trial_id = ?",
                (trial_id,),
            ).fetchone()
            succeeded = int(succeeded or 0)
            token_row = connection.execute(
                """
                SELECT AVG(prompt_tokens), AVG(completion_tokens), SUM(completion_tokens)
                FROM request_results
                WHERE trial_id = ? AND outcome = 'success'
                """,
                (trial_id,),
            ).fetchone()
            duration_s = duration_ns / 1e9
            summary = TrialSummary(
                total=total,
                succeeded=succeeded,
                failed=total - succeeded,
                request_throughput=succeeded / duration_s,
                output_token_throughput=(token_row[2] or 0) / duration_s,
                mean_input_tokens=token_row[0],
                mean_output_tokens=token_row[1],
                ttft=_distribution(connection, trial_id, "ttft_ms"),
                e2e=_distribution(connection, trial_id, "e2e_ms"),
                tpot=_distribution(connection, trial_id, "tpot_ms"),
                itl=_distribution(connection, trial_id, "itl_ms"),
                decode_throughput=_distribution(
                    connection, trial_id, "decode_throughput"
                ),
            )
            connection.execute(
                "UPDATE trials SET status='completed', summary_json=?, completed_at=CURRENT_TIMESTAMP "
                "WHERE trial_id=?",
                (_json(asdict(summary)), trial_id),
            )
            return summary

    async def _writer(self) -> None:
        batch: list[RequestResult] = []
        while True:
            try:
                item = await asyncio.wait_for(
                    self.queue.get(), timeout=self.flush_interval_s
                )
            except asyncio.TimeoutError:
                if batch:
                    await asyncio.to_thread(_write_batch, self.path, batch)
                    batch.clear()
                continue
            if item is None:
                if batch:
                    await asyncio.to_thread(_write_batch, self.path, batch)
                self.queue.task_done()
                return
            batch.append(item)
            self.queue.task_done()
            if len(batch) >= self.batch_size:
                await asyncio.to_thread(_write_batch, self.path, batch)
                batch.clear()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.path)
        connection.execute("PRAGMA journal_mode=WAL")
        connection.execute("PRAGMA synchronous=NORMAL")
        return connection


def _write_batch(path: Path, batch: list[RequestResult]) -> None:
    request_rows = []
    metric_rows = []
    for result in batch:
        spec = result.spec
        request_rows.append(
            (
                spec.request_id,
                spec.attempt_id,
                spec.trial_id,
                spec.source_request_id,
                spec.session_id,
                spec.turn_id,
                result.outcome.value,
                result.scheduled_offset_ns,
                result.started_offset_ns,
                result.first_output_offset_ns,
                result.completed_offset_ns,
                json.dumps(result.token_offsets_ns, separators=(",", ":")),
                result.prompt_tokens,
                result.completion_tokens,
                result.cached_tokens,
                result.http_status,
                result.error_code,
                result.error_message,
            )
        )
        metric_rows.extend(
            (spec.trial_id, spec.request_id, metric, value, FORMULA_VERSION)
            for metric, value in request_metric_samples(result)
        )
    with sqlite3.connect(path) as connection:
        connection.executemany(
            """
            INSERT INTO request_results(
              request_id, attempt_id, trial_id, source_request_id, session_id, turn_id,
              outcome, scheduled_ns, started_ns, first_output_ns, completed_ns,
              token_offsets_json, prompt_tokens, completion_tokens, cached_tokens,
              http_status, error_code, error_message
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            request_rows,
        )
        connection.executemany(
            "INSERT INTO metric_samples(trial_id, request_id, metric, value, formula_version) "
            "VALUES (?, ?, ?, ?, ?)",
            metric_rows,
        )


def _distribution(
    connection: sqlite3.Connection, trial_id: str, metric: str
) -> MetricDistribution:
    count, mean, minimum, maximum = connection.execute(
        "SELECT COUNT(*), AVG(value), MIN(value), MAX(value) FROM metric_samples "
        "WHERE trial_id=? AND metric=?",
        (trial_id, metric),
    ).fetchone()
    return MetricDistribution(
        count=count,
        mean=mean,
        minimum=minimum,
        maximum=maximum,
        p50=_percentile(connection, trial_id, metric, count, 50),
        p90=_percentile(connection, trial_id, metric, count, 90),
        p95=_percentile(connection, trial_id, metric, count, 95),
        p99=_percentile(connection, trial_id, metric, count, 99),
    )


def _percentile(
    connection: sqlite3.Connection,
    trial_id: str,
    metric: str,
    count: int,
    percentile: float,
) -> float | None:
    if count == 0:
        return None
    position = (count - 1) * percentile / 100
    lower = math.floor(position)
    upper = math.ceil(position)
    lower_value = _ordered_value(connection, trial_id, metric, lower)
    if upper == lower:
        return lower_value
    upper_value = _ordered_value(connection, trial_id, metric, upper)
    return lower_value + (upper_value - lower_value) * (position - lower)


def _ordered_value(
    connection: sqlite3.Connection, trial_id: str, metric: str, offset: int
) -> float:
    return connection.execute(
        "SELECT value FROM metric_samples WHERE trial_id=? AND metric=? "
        "ORDER BY value LIMIT 1 OFFSET ?",
        (trial_id, metric, offset),
    ).fetchone()[0]


def _json(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
