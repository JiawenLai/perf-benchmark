from __future__ import annotations

import asyncio
import json
import math
import sqlite3
from dataclasses import asdict, dataclass
from pathlib import Path

from perf_benchmark.core.events import (
    EventEnvelope,
    RequestCompleted,
    RequestFailed,
    RunPhase,
    SessionCompleted,
    SessionFailed,
    SessionStarted,
)
from perf_benchmark.core.runtime import RequestResult
from perf_benchmark.results.formulas import FORMULA_VERSION, request_metric_samples
from perf_benchmark.results.quality import (
    GoodputSummary,
    MetricCriterion,
    SlaSummary,
    calculate_goodput,
    evaluate_sla,
)
from perf_benchmark.results.schema import initialize_schema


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
    sessions_started: int
    sessions_completed: int
    sessions_failed: int
    session_duration: MetricDistribution
    goodput: GoodputSummary
    sla: SlaSummary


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
        self.queue: asyncio.Queue[EventEnvelope | None] = asyncio.Queue(queue_size)
        self.worker: asyncio.Task | None = None
        with self._connect() as connection:
            initialize_schema(connection)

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
        if event.phase is not RunPhase.STEADY:
            return
        if self.worker is None:
            raise RuntimeError("result store is not started")
        if isinstance(
            event.payload,
            (RequestCompleted, RequestFailed, SessionStarted, SessionCompleted, SessionFailed),
        ):
            await self.queue.put(event)

    async def close(self) -> None:
        if self.worker is None:
            return
        await self.queue.put(None)
        await self.worker
        self.worker = None

    def finalize_trial(
        self,
        trial_id: str,
        *,
        duration_ns: int,
        goodput_criteria: tuple[MetricCriterion, ...] = (),
        sla_criteria: tuple[MetricCriterion, ...] = (),
        sla_logic: str = "all",
    ) -> TrialSummary:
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
            sessions_started, sessions_completed = connection.execute(
                "SELECT COUNT(*), SUM(outcome = 'success') FROM session_results "
                "WHERE trial_id = ?",
                (trial_id,),
            ).fetchone()
            sessions_completed = int(sessions_completed or 0)
            sessions_failed = connection.execute(
                "SELECT COUNT(*) FROM session_results WHERE trial_id=? AND outcome='failed'",
                (trial_id,),
            ).fetchone()[0]
            ttft = _distribution(connection, trial_id, "ttft_ms")
            e2e = _distribution(connection, trial_id, "e2e_ms")
            tpot = _distribution(connection, trial_id, "tpot_ms")
            decode_throughput = _distribution(
                connection, trial_id, "decode_throughput"
            )
            session_duration = _distribution(
                connection, trial_id, "session_duration_ms"
            )
            goodput = calculate_goodput(
                connection,
                trial_id,
                duration_s=duration_s,
                succeeded=succeeded,
                criteria=goodput_criteria,
            )
            sla = evaluate_sla(
                {
                    "request_throughput": succeeded / duration_s,
                    "output_token_throughput": (token_row[2] or 0) / duration_s,
                    **_distribution_values("ttft", ttft),
                    **_distribution_values("e2e", e2e),
                    **_distribution_values("tpot", tpot),
                    **_distribution_values("decode_throughput", decode_throughput),
                },
                sla_criteria,
                sla_logic,
            )
            summary = TrialSummary(
                total=total,
                succeeded=succeeded,
                failed=total - succeeded,
                request_throughput=succeeded / duration_s,
                output_token_throughput=(token_row[2] or 0) / duration_s,
                mean_input_tokens=token_row[0],
                mean_output_tokens=token_row[1],
                ttft=ttft,
                e2e=e2e,
                tpot=tpot,
                itl=_distribution(connection, trial_id, "itl_ms"),
                decode_throughput=decode_throughput,
                sessions_started=sessions_started,
                sessions_completed=sessions_completed,
                sessions_failed=sessions_failed,
                session_duration=session_duration,
                goodput=goodput,
                sla=sla,
            )
            connection.execute(
                "UPDATE trials SET status='completed', summary_json=?, completed_at=CURRENT_TIMESTAMP "
                "WHERE trial_id=?",
                (_json(asdict(summary)), trial_id),
            )
            return summary

    async def _writer(self) -> None:
        batch: list[EventEnvelope] = []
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
        connection.execute("PRAGMA temp_store=FILE")
        return connection


def _write_batch(path: Path, batch: list[EventEnvelope]) -> None:
    request_rows = []
    metric_rows = []
    session_events = []
    for event in batch:
        if isinstance(event.payload, (SessionStarted, SessionCompleted, SessionFailed)):
            session_events.append(event)
            continue
        result = event.payload.result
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
        for event in session_events:
            payload = event.payload
            if isinstance(payload, SessionStarted):
                connection.execute(
                    "INSERT INTO session_results(session_id, trial_id, source_unit_id, started_ns) "
                    "VALUES (?, ?, ?, ?)",
                    (
                        payload.session_id,
                        event.trial_id,
                        payload.source_unit_id,
                        event.monotonic_offset_ns,
                    ),
                )
                continue
            outcome = "success" if isinstance(payload, SessionCompleted) else "failed"
            error_code = payload.error_code if isinstance(payload, SessionFailed) else None
            started = connection.execute(
                "SELECT started_ns FROM session_results WHERE session_id=?",
                (payload.session_id,),
            ).fetchone()
            if started is None:
                raise RuntimeError(f"session terminal event has no start: {payload.session_id}")
            connection.execute(
                "UPDATE session_results SET outcome=?, completed_ns=?, turns_completed=?, "
                "error_code=? WHERE session_id=?",
                (
                    outcome,
                    event.monotonic_offset_ns,
                    payload.turns_completed,
                    error_code,
                    payload.session_id,
                ),
            )
            connection.execute(
                "INSERT INTO metric_samples(trial_id, request_id, metric, value, formula_version) "
                "VALUES (?, ?, 'session_duration_ms', ?, ?)",
                (
                    event.trial_id,
                    payload.session_id,
                    (event.monotonic_offset_ns - started[0]) / 1_000_000,
                    FORMULA_VERSION,
                ),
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


def _distribution_values(
    prefix: str, distribution: MetricDistribution
) -> dict[str, float | None]:
    return {
        f"{prefix}_mean": distribution.mean,
        f"{prefix}_p50": distribution.p50,
        f"{prefix}_p90": distribution.p90,
        f"{prefix}_p95": distribution.p95,
        f"{prefix}_p99": distribution.p99,
    }


def _json(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
