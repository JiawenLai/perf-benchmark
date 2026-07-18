from __future__ import annotations
import asyncio
import json
import math
import sqlite3
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Mapping
from perf_benchmark.core.events import (
    EventEnvelope,
    RequestCompleted,
    RequestFailed,
    RunPhase,
    SessionCompleted,
    SessionFailed,
    SessionStarted,
)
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
def trial_metric_values(summary: TrialSummary) -> dict[str, float]:
    values = {
        "request_throughput": summary.request_throughput,
        "output_token_throughput": summary.output_token_throughput,
        **_distribution_values("ttft", summary.ttft),
        **_distribution_values("e2e", summary.e2e),
        **_distribution_values("tpot", summary.tpot),
        **_distribution_values("decode_throughput", summary.decode_throughput),
    }
    return {name: value for name, value in values.items() if value is not None}
@dataclass(frozen=True, slots=True)
class OutboxRecord:
    outbox_id: int
    run_id: str
    kind: str
    payload: dict[str, object]
    attempts: int
class ResultPersistenceError(RuntimeError):
    pass
class _ObservedQueue(asyncio.Queue):
    def __init__(self, maxsize: int) -> None:
        super().__init__(maxsize)
        self.high_water = 0
    def put_nowait(self, item) -> None:
        super().put_nowait(item)
        if item is not None:
            self.high_water = max(self.high_water, self.qsize())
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
        self.queue: _ObservedQueue = _ObservedQueue(queue_size)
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
        selection: dict | None = None,
    ) -> None:
        with self._connect() as connection:
            connection.execute(
                "INSERT INTO trials(trial_id, run_id, status, workload_kind, workload_config_json, selection_manifest_json) "
                "VALUES (?, ?, 'running', ?, ?, ?)",
                (trial_id, run_id, workload_kind, _json(config), _json(selection) if selection else None),
            )
    def complete_run(
        self,
        run_id: str,
        *,
        outbox_kinds: tuple[str, ...] = (),
    ) -> None:
        with self._connect() as connection:
            connection.execute(
                "UPDATE runs SET status='completed', "
                "completed_at=COALESCE(completed_at, CURRENT_TIMESTAMP) "
                "WHERE run_id=?",
                (run_id,),
            )
            if outbox_kinds:
                incomplete = connection.execute(
                    "SELECT COUNT(*) FROM trials WHERE run_id=? "
                    "AND (status != 'completed' OR summary_json IS NULL)",
                    (run_id,),
                ).fetchone()[0]
                if incomplete:
                    raise RuntimeError("cannot project a run with incomplete trials")
                payload = _run_projection(connection, run_id)
                connection.executemany(
                    "INSERT INTO result_outbox(run_id, kind, payload_json) "
                    "VALUES (?, ?, ?) ON CONFLICT(run_id, kind) DO NOTHING",
                    ((run_id, kind, _json(payload)) for kind in outbox_kinds),
                )
    def pending_outbox(self, *, limit: int = 100) -> tuple[OutboxRecord, ...]:
        if limit <= 0:
            raise ValueError("outbox limit must be positive")
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT outbox_id, run_id, kind, payload_json, attempts "
                "FROM result_outbox WHERE status='pending' "
                "ORDER BY outbox_id LIMIT ?",
                (limit,),
            ).fetchall()
        return tuple(
            OutboxRecord(row[0], row[1], row[2], json.loads(row[3]), row[4])
            for row in rows
        )
    def mark_outbox_delivered(self, record: OutboxRecord) -> None:
        with self._connect() as connection:
            connection.execute(
                "UPDATE result_outbox SET status='delivered', attempts=attempts+1, "
                "last_error=NULL, delivered_at=CURRENT_TIMESTAMP "
                "WHERE outbox_id=? AND status='pending'",
                (record.outbox_id,),
            )
            _record_post_process(
                connection, record.run_id, record.kind, "completed", None
            )
    def mark_outbox_failed(self, record: OutboxRecord, error: BaseException) -> None:
        message = str(error)
        with self._connect() as connection:
            connection.execute(
                "UPDATE result_outbox SET attempts=attempts+1, last_error=? "
                "WHERE outbox_id=? AND status='pending'",
                (message, record.outbox_id),
            )
            _record_post_process(
                connection, record.run_id, record.kind, "failed", message
            )
    def record_post_process_failure(
        self, run_id: str, kind: str, error: BaseException
    ) -> None:
        with self._connect() as connection:
            _record_post_process(connection, run_id, kind, "failed", str(error))
    def fail_run(self, run_id: str, error: BaseException) -> None:
        with self._connect() as connection:
            connection.execute(
                "UPDATE runs SET status='failed', completed_at=CURRENT_TIMESTAMP, error=? "
                "WHERE run_id=?",
                (str(error), run_id),
            )
    def fail_trial(self, trial_id: str, error: BaseException) -> None:
        status = "incomplete_persistence" if isinstance(error, ResultPersistenceError) else "failed"
        with self._connect() as connection:
            connection.execute(
                "UPDATE trials SET status=?, completed_at=CURRENT_TIMESTAMP, error=? "
                "WHERE trial_id=?",
                (status, str(error), trial_id),
            )
    async def start(self) -> None:
        if self.worker is not None:
            raise RuntimeError("result store already started")
        self.worker = asyncio.create_task(self._writer())
    @property
    def queue_high_water(self) -> int:
        return self.queue.high_water
    async def handle_event(self, event: EventEnvelope) -> None:
        if event.phase is not RunPhase.STEADY:
            return
        if self.worker is None:
            raise RuntimeError("result store is not started")
        if isinstance(
            event.payload,
            (RequestCompleted, RequestFailed, SessionStarted, SessionCompleted, SessionFailed),
        ):
            await self._enqueue(event)
    async def close(self) -> None:
        if self.worker is None:
            return
        worker = self.worker
        try:
            await self._enqueue(None)
            await worker
        finally:
            self.worker = None
    async def _enqueue(self, item: EventEnvelope | None) -> None:
        worker = self.worker
        if worker is None:
            raise RuntimeError("result store is not started")
        if worker.done():
            raise worker.exception() or RuntimeError("result writer stopped")
        put = asyncio.create_task(self.queue.put(item))
        done, _ = await asyncio.wait((put, worker), return_when=asyncio.FIRST_COMPLETED)
        if worker in done:
            put.cancel()
            await asyncio.gather(put, return_exceptions=True)
            raise worker.exception() or RuntimeError("result writer stopped")
        await put
    def finalize_trial(
        self,
        trial_id: str,
        *,
        duration_ns: int,
        goodput_criteria: tuple[MetricCriterion, ...] = (),
        sla_criteria: tuple[MetricCriterion, ...] = (),
        sla_logic: str = "all",
        diagnostics: Mapping[str, object] | None = None,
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
                "UPDATE trials SET status='completed', summary_json=?, diagnostics_json=?, "
                "completed_at=CURRENT_TIMESTAMP "
                "WHERE trial_id=?",
                (_json(asdict(summary)), _json(diagnostics or {}), trial_id),
            )
            return summary
    async def _writer(self) -> None:
        batch: list[EventEnvelope] = []
        async def flush() -> None:
            if not batch:
                return
            try:
                await asyncio.to_thread(_write_batch, self.path, batch)
            except Exception as error:
                raise ResultPersistenceError(str(error)) from error
            batch.clear()
        while True:
            try:
                item = await asyncio.wait_for(
                    self.queue.get(), timeout=self.flush_interval_s
                )
            except asyncio.TimeoutError:
                await flush()
                continue
            if item is None:
                await flush()
                self.queue.task_done()
                return
            batch.append(item)
            self.queue.task_done()
            if len(batch) >= self.batch_size:
                await flush()
    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.path)
        connection.execute("PRAGMA journal_mode=WAL")
        connection.execute("PRAGMA synchronous=NORMAL")
        connection.execute("PRAGMA temp_store=FILE")
        return connection
def _run_projection(connection: sqlite3.Connection, run_id: str) -> dict[str, object]:
    run = connection.execute(
        "SELECT status, effective_config_json, manifest_json, started_at, completed_at "
        "FROM runs WHERE run_id=?",
        (run_id,),
    ).fetchone()
    if run is None:
        raise KeyError(f"unknown run {run_id!r}")
    effective_config = json.loads(run[1])
    target = effective_config.get("target", {})
    dataset = effective_config.get("dataset", {})
    trials = connection.execute(
        "SELECT trial_id, status, workload_kind, workload_config_json, selection_manifest_json, summary_json, "
        "started_at, completed_at FROM trials WHERE run_id=? ORDER BY trial_id",
        (run_id,),
    ).fetchall()
    return {
        "schema_version": 1,
        "run": {
            "run_id": run_id,
            "status": run[0],
            "started_at": run[3],
            "completed_at": run[4],
        },
        "target": {key: target.get(key) for key in ("model", "protocol")},
        "dataset": {
            key: dataset.get(key) for key in ("format", "adapter", "builder")
        },
        "manifest": json.loads(run[2]),
        "trials": [
            {
                "trial_id": row[0],
                "status": row[1],
                "workload_kind": row[2],
                "workload_config": json.loads(row[3]),
                "selection": json.loads(row[4]) if row[4] else None,
                "summary": json.loads(row[5]),
                "started_at": row[6],
                "completed_at": row[7],
            }
            for row in trials
        ],
    }
def _record_post_process(
    connection: sqlite3.Connection,
    run_id: str,
    kind: str,
    status: str,
    error: str | None,
) -> None:
    connection.execute(
        "INSERT INTO post_process_results(run_id, kind, status, error) "
        "VALUES (?, ?, ?, ?) "
        "ON CONFLICT(run_id, kind) DO UPDATE SET "
        "status=excluded.status, error=excluded.error, "
        "completed_at=CURRENT_TIMESTAMP",
        (run_id, kind, status, error),
    )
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
