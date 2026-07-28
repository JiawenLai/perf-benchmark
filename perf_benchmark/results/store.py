from __future__ import annotations
import asyncio
import json
import math
import sqlite3
import uuid
from collections import namedtuple
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import Mapping
from perf_benchmark.core.events import (
    EventEnvelope,
    PermitUnmet,
    RequestCancelled,
    RequestCompleted,
    RequestFailed,
    RequestRetried,
    RequestAdmissionTerminated,
    RunPhase,
    SessionCompleted,
    SessionFailed,
    SessionStarted,
)
from perf_benchmark.core.models import CriteriaLogic, MetricName
from perf_benchmark.results.formulas import (
    FORMULA_VERSION,
    persisted_metric_values,
    request_metric_samples,
    workload_throughput_windows,
)
from perf_benchmark.results.quality import (
    MetricCriterion,
    calculate_goodput,
    evaluate_criteria,
)
from perf_benchmark.results.schema import CURRENT_SCHEMA_VERSION, initialize_schema
from perf_benchmark.results.models import (
    MetricDistribution,
    TrialSummary,
    metric_distribution_values,
    trial_metric_values as trial_metric_values,
)
from perf_benchmark.results.metric_points import (
    insert_summary_metric_points,
    load_summary_from_metric_points,
)


@dataclass(frozen=True, slots=True)
class OutboxRecord:
    outbox_id: int
    run_id: str
    kind: str
    payload: dict[str, object]
    attempts: int


_LogicalOperationKind = Enum(
    "_LogicalOperationKind",
    {name.upper(): name for name in ("retry", "attempt", "terminal", "terminal_without_attempt")},
    type=str,
)
_LogicalOperation = namedtuple(
    "_LogicalOperation",
    "kind request_id trial_id phase source_request_id session_id turn_id outcome "
    "terminal_reason attempt_id offered_ns completed_ns",
    defaults=(None,) * 10,
)


class ResultPersistenceError(RuntimeError):
    trial_status = "incomplete_persistence"


class SchedulingExecution(str, Enum):
    MEASURED = "measured"
    REQUEST_WARMUP = "request"
    FIRST_TURN_WARMUP = "first-turn"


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
                (
                    trial_id,
                    run_id,
                    workload_kind,
                    _json(config),
                    _json(selection) if selection else None,
                ),
            )

    def record_trial_scheduling(
        self,
        run_id: str,
        trial_id: str,
        *,
        execution: SchedulingExecution,
        policy_manifest: dict[str, object],
    ) -> None:
        if not isinstance(execution, SchedulingExecution):
            raise TypeError("scheduling execution must be a SchedulingExecution")
        with self._connect() as connection:
            row = connection.execute(
                "SELECT manifest_json FROM runs WHERE run_id=?", (run_id,)
            ).fetchone()
            if row is None:
                raise ValueError(f"unknown run: {run_id}")
            manifest = json.loads(row[0])
            scheduling = manifest.setdefault("scheduling", {})
            trial = scheduling.setdefault(trial_id, {})
            if execution is SchedulingExecution.MEASURED:
                trial[execution.value] = policy_manifest
            else:
                trial.setdefault("warmup", []).append(
                    {"kind": execution.value, **policy_manifest}
                )
            connection.execute(
                "UPDATE runs SET manifest_json=? WHERE run_id=?",
                (_json(manifest), run_id),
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
                    "AND (status != 'completed' OR NOT EXISTS ("
                    "SELECT 1 FROM metric_points WHERE metric_points.trial_id=trials.trial_id))",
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
            OutboxRecord(row[0], row[1], row[2], json.loads(row[3]), row[4]) for row in rows
        )

    def mark_outbox_delivered(self, record: OutboxRecord) -> None:
        with self._connect() as connection:
            connection.execute(
                "UPDATE result_outbox SET status='delivered', attempts=attempts+1, "
                "last_error=NULL, payload_json='{}', delivered_at=CURRENT_TIMESTAMP "
                "WHERE outbox_id=? AND status='pending'",
                (record.outbox_id,),
            )

    def mark_outbox_failed(self, record: OutboxRecord, error: BaseException) -> None:
        message = str(error)
        with self._connect() as connection:
            connection.execute(
                "UPDATE result_outbox SET attempts=attempts+1, last_error=? "
                "WHERE outbox_id=? AND status='pending'",
                (message, record.outbox_id),
            )

    def begin_post_process(
        self, run_id: str, kind: str, plugin_name: str, plugin_version: str, config: Mapping
    ) -> str:
        execution_id = uuid.uuid4().hex
        with self._connect() as connection:
            connection.execute(
                "INSERT INTO post_process_executions("
                "execution_id, run_id, kind, plugin_name, plugin_version, config_json, status"
                ") VALUES (?, ?, ?, ?, ?, ?, 'running')",
                (execution_id, run_id, kind, plugin_name, plugin_version, _json(dict(config))),
            )
        return execution_id

    def finish_post_process(
        self,
        execution_id: str,
        *,
        status: str,
        artifact_path: str | None = None,
        artifact_hash: str | None = None,
        error: str | None = None,
    ) -> None:
        if status not in {"completed", "failed"}:
            raise ValueError("post-process status must be completed or failed")
        with self._connect() as connection:
            current = connection.execute(
                "SELECT status FROM post_process_executions WHERE execution_id=?",
                (execution_id,),
            ).fetchone()
            if current is None:
                raise ValueError(f"unknown post-process execution: {execution_id}")
            if current[0] != "running":
                raise RuntimeError(
                    f"post-process execution {execution_id} is already {current[0]}"
                )
            updated = connection.execute(
                "UPDATE post_process_executions SET status=?, artifact_path=?, artifact_hash=?, "
                "completed_at=CURRENT_TIMESTAMP, error=? "
                "WHERE execution_id=? AND status='running'",
                (status, artifact_path, artifact_hash, error, execution_id),
            )
            if updated.rowcount != 1:
                raise RuntimeError(
                    f"post-process execution {execution_id} did not finalize from running"
                )

    def fail_run(self, run_id: str, error: BaseException) -> None:
        with self._connect() as connection:
            connection.execute(
                "UPDATE runs SET status='failed', completed_at=CURRENT_TIMESTAMP, error=? "
                "WHERE run_id=?",
                (str(error), run_id),
            )

    def fail_trial(self, trial_id: str, error: BaseException) -> None:
        status = getattr(error, "trial_status", "failed")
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
        if event.phase is RunPhase.WARMUP or not isinstance(
            event.payload,
            (
                RequestCompleted,
                RequestFailed,
                RequestCancelled,
                RequestRetried,
                RequestAdmissionTerminated,
                PermitUnmet,
                SessionStarted,
                SessionCompleted,
                SessionFailed,
            ),
        ):
            return
        if self.worker is None:
            raise RuntimeError("result store is not started")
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
        if worker in done and (item is not None or worker.exception() is not None):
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
        sweep_guard_criteria: tuple[MetricCriterion, ...] = (),
        sweep_guard_logic: CriteriaLogic = CriteriaLogic.ALL,
        capacity_criteria: tuple[MetricCriterion, ...] = (),
        capacity_logic: CriteriaLogic = CriteriaLogic.ALL,
        threshold_tolerance_pct: float = 0,
        diagnostics: Mapping[str, object] | None = None,
    ) -> TrialSummary:
        if duration_ns <= 0:
            raise ValueError("duration_ns must be positive")
        with self._connect() as connection:
            total, admitted, succeeded, rejected, expired, attempts, retries = connection.execute(
                "SELECT COUNT(*), SUM(attempt_count > 0), SUM(outcome = 'success'), "
                "SUM(outcome = 'rejected'), "
                "SUM(outcome = 'expired'), SUM(attempt_count), SUM(retry_count) "
                "FROM logical_requests WHERE trial_id = ? AND outcome IS NOT NULL",
                (trial_id,),
            ).fetchone()
            succeeded, rejected, expired = (
                int(succeeded or 0), int(rejected or 0), int(expired or 0)
            )
            admitted = int(admitted or 0)
            unmet_permits = connection.execute(
                "SELECT COUNT(*) FROM arrival_facts "
                "WHERE trial_id=? AND kind='unmet_permit'",
                (trial_id,),
            ).fetchone()[0]
            token_row = connection.execute(
                """
                SELECT AVG(prompt_tokens), AVG(completion_tokens), SUM(completion_tokens),
                       SUM(prompt_tokens), SUM(completion_tokens), SUM(cached_tokens),
                       AVG(CASE WHEN completed_ns > started_ns
                                THEN completion_tokens / ((completed_ns-started_ns) / 1000000000.0)
                           END),
                       AVG(CASE WHEN completion_tokens > 1 AND json_array_length(itl_ns_json) > 0
                                THEN (completion_tokens - 1.0) / json_array_length(itl_ns_json)
                           END)
                FROM request_results
                WHERE trial_id = ? AND outcome = 'success'
                """,
                (trial_id,),
            ).fetchone()
            workload_rows = [
                (int(row[0]), int(row[1] or 0), int(row[2] or 0), int(row[3] or 0))
                for row in connection.execute(
                    "SELECT completed_ns, prompt_tokens, completion_tokens, cached_tokens "
                    "FROM request_results WHERE trial_id=? AND outcome='success' "
                    "AND prompt_tokens IS NOT NULL AND completion_tokens IS NOT NULL "
                    "ORDER BY completed_ns",
                    (trial_id,),
                ).fetchall()
            ]
            duration_s = duration_ns / 1e9
            sessions_started, sessions_completed, sessions_failed = connection.execute(
                "SELECT COUNT(*), COALESCE(SUM(outcome = 'success'), 0), "
                "COALESCE(SUM(outcome = 'failed'), 0) FROM session_results WHERE trial_id = ?",
                (trial_id,),
            ).fetchone()
            distributions = {name: _distribution(connection, trial_id, name) for name in MetricName}
            goodput = calculate_goodput(
                connection,
                trial_id,
                duration_s=duration_s,
                succeeded=succeeded,
                criteria=goodput_criteria,
            )
            trial_values = {
                "request_throughput": succeeded / duration_s,
                "output_token_throughput": (token_row[2] or 0) / duration_s,
                **metric_distribution_values("ttft", distributions[MetricName.TTFT_MS]),
                **metric_distribution_values("e2e", distributions[MetricName.E2E_MS]),
                **metric_distribution_values("tpot", distributions[MetricName.TPOT_MS]),
                **metric_distribution_values(
                    MetricName.DECODE_THROUGHPUT.value,
                    distributions[MetricName.DECODE_THROUGHPUT],
                    descending=True,
                ),
            }
            sweep_guard = evaluate_criteria(
                trial_values,
                sweep_guard_criteria,
                sweep_guard_logic,
                threshold_tolerance_pct=threshold_tolerance_pct,
            )
            capacity = evaluate_criteria(
                trial_values,
                capacity_criteria,
                capacity_logic,
                threshold_tolerance_pct=threshold_tolerance_pct,
            )
            summary = TrialSummary(
                total=total,
                succeeded=succeeded,
                failed=total - succeeded - rejected - expired,
                request_throughput=succeeded / duration_s,
                session_arrival_rate=sessions_started / duration_s,
                output_token_throughput=(token_row[2] or 0) / duration_s,
                mean_input_tokens=token_row[0],
                mean_output_tokens=token_row[1],
                ttft=distributions[MetricName.TTFT_MS],
                e2e=distributions[MetricName.E2E_MS],
                tpot=distributions[MetricName.TPOT_MS],
                itl=distributions[MetricName.ITL_MS],
                decode_throughput=distributions[MetricName.DECODE_THROUGHPUT],
                prefill_throughput=distributions[MetricName.PREFILL_THROUGHPUT],
                sessions_started=sessions_started,
                sessions_completed=sessions_completed,
                sessions_failed=sessions_failed,
                session_success_rate=(
                    sessions_completed / sessions_started if sessions_started else 0.0
                ),
                session_duration=distributions[MetricName.SESSION_DURATION_MS],
                goodput=goodput,
                sweep_guard=sweep_guard,
                capacity=capacity,
                total_prompt_tokens=token_row[3],
                total_completion_tokens=token_row[4],
                total_cached_tokens=token_row[5],
                total_new_prompt_tokens=max((token_row[3] or 0) - (token_row[5] or 0), 0),
                input_token_throughput=(token_row[3] or 0) / duration_s,
                cached_prompt_throughput=(token_row[5] or 0) / duration_s,
                new_prompt_throughput=max((token_row[3] or 0) - (token_row[5] or 0), 0)
                / duration_s,
                mean_output_throughput=token_row[6],
                total_token_throughput=((token_row[3] or 0) + (token_row[4] or 0)) / duration_s,
                decode_throughput_harmonic_mean=(
                    1000 / distributions[MetricName.TPOT_MS].mean
                    if distributions[MetricName.TPOT_MS].mean
                    else None
                ),
                avg_decoded_tokens_per_iter=token_row[7],
                approx_spec_acceptance_rate=(
                    max(0.0, min(1.0, 1.0 - 1.0 / token_row[7]))
                    if token_row[7] and token_row[7] > 1
                    else None
                ),
                workload_windows=workload_throughput_windows(workload_rows, duration_ns),
                duration_s=duration_s,
                rejected=rejected,
                expired=expired,
                attempts=int(attempts or 0),
                retries=int(retries or 0),
                offered=total,
                admitted=admitted,
                unmet_permits=unmet_permits,
            )
            insert_summary_metric_points(connection, trial_id, summary)
            connection.execute(
                "UPDATE trials SET status='completed', diagnostics_json=?, "
                "completed_at=CURRENT_TIMESTAMP "
                "WHERE trial_id=?",
                (_json(diagnostics or {}), trial_id),
            )
            connection.execute("DELETE FROM metric_samples WHERE trial_id=?", (trial_id,))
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
                item = await asyncio.wait_for(self.queue.get(), timeout=self.flush_interval_s)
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
        "SELECT trial_id, status, workload_kind, workload_config_json, selection_manifest_json, "
        "started_at, completed_at FROM trials WHERE run_id=? ORDER BY trial_id",
        (run_id,),
    ).fetchall()
    return {
        "schema_version": CURRENT_SCHEMA_VERSION,
        "run": {
            "run_id": run_id,
            "status": run[0],
            "started_at": run[3],
            "completed_at": run[4],
        },
        "target": {key: target.get(key) for key in ("model", "protocol")},
        "dataset": {key: dataset.get(key) for key in ("format", "adapter", "builder")},
        "manifest": json.loads(run[2]),
        "trials": [
            {
                "trial_id": row[0],
                "status": row[1],
                "workload_kind": row[2],
                "workload_config": json.loads(row[3]),
                "selection": json.loads(row[4]) if row[4] else None,
                "summary": load_summary_from_metric_points(connection, row[0]),
                "started_at": row[5],
                "completed_at": row[6],
            }
            for row in trials
        ],
    }


def _write_batch(path: Path, batch: list[EventEnvelope]) -> None:
    request_rows = []
    logical_operations = []
    metric_rows = []
    session_events = []
    arrival_rows = []
    for event in batch:
        if isinstance(event.payload, (SessionStarted, SessionCompleted, SessionFailed)):
            session_events.append(event)
            continue
        if isinstance(event.payload, RequestRetried):
            logical_operations.append(
                _LogicalOperation(_LogicalOperationKind.RETRY, event.payload.request_id)
            )
            continue
        if isinstance(event.payload, PermitUnmet):
            arrival_rows.append(
                (
                    event.event_id,
                    event.trial_id,
                    event.phase.value,
                    "unmet_permit",
                    event.payload.due_offset_ns,
                    event.payload.reason,
                )
            )
            continue
        if isinstance(event.payload, RequestAdmissionTerminated):
            logical_operations.append(
                _LogicalOperation(
                    _LogicalOperationKind.TERMINAL_WITHOUT_ATTEMPT,
                    event.payload.request_id,
                    event.trial_id,
                    event.phase.value,
                    event.payload.source_request_id, None, None, event.payload.outcome.value,
                    event.payload.reason, None,
                    event.monotonic_offset_ns, event.monotonic_offset_ns,
                )
            )
            continue
        result = event.payload.result
        spec = result.spec
        request_rows.append(
            (
                spec.attempt_id,
                spec.request_id,
                spec.trial_id,
                event.phase.value,
                spec.source_request_id,
                spec.session_id,
                spec.turn_id,
                result.outcome.value,
                result.scheduled_offset_ns,
                result.started_offset_ns,
                result.first_output_offset_ns,
                result.completed_offset_ns,
                "[]",
                json.dumps(
                    tuple(
                        current - previous
                        for previous, current in zip(
                            result.token_offsets_ns, result.token_offsets_ns[1:]
                        )
                    ),
                    separators=(",", ":"),
                ),
                result.prompt_tokens,
                result.completion_tokens,
                result.cached_tokens,
                result.http_status,
                result.error_code,
                result.error_message,
            )
        )
        logical_operations.append(
            _LogicalOperation(
                _LogicalOperationKind.TERMINAL
                if event.payload.logical_terminal
                else _LogicalOperationKind.ATTEMPT,
                spec.request_id,
                spec.trial_id,
                event.phase.value,
                spec.source_request_id,
                spec.session_id,
                spec.turn_id,
                result.outcome.value,
                None,
                spec.attempt_id,
                result.scheduled_offset_ns,
                result.completed_offset_ns,
            )
        )
        metric_rows.extend(
            (spec.trial_id, spec.attempt_id, metric, value, FORMULA_VERSION)
            for metric, value in request_metric_samples(result)
            if metric is not MetricName.ITL_MS
        )
    with sqlite3.connect(path) as connection:
        connection.executemany(
            "INSERT INTO arrival_facts("
            "event_id, trial_id, phase, kind, due_offset_ns, reason"
            ") VALUES (?, ?, ?, ?, ?, ?)",
            arrival_rows,
        )
        connection.executemany(
            """
            INSERT INTO request_results(
              attempt_id, request_id, trial_id, phase, source_request_id, session_id, turn_id,
              outcome, scheduled_ns, started_ns, first_output_ns, completed_ns,
              token_offsets_json, itl_ns_json, prompt_tokens, completion_tokens, cached_tokens,
              http_status, error_code, error_message
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            request_rows,
        )
        for operation in logical_operations:
            if operation.kind is _LogicalOperationKind.RETRY:
                connection.execute(
                    "UPDATE logical_requests SET retry_count=retry_count+1 WHERE request_id=?",
                    (operation.request_id,),
                )
                continue
            terminal = operation.kind is not _LogicalOperationKind.ATTEMPT
            statement = (
                """
                INSERT INTO logical_requests(
                  request_id, trial_id, phase, source_request_id, session_id, turn_id, outcome,
                  terminal_reason, terminal_attempt_id, offered_ns, completed_ns, attempt_count
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(request_id) DO UPDATE SET
                  outcome=CASE WHEN ? THEN excluded.outcome ELSE logical_requests.outcome END,
                  terminal_reason=CASE WHEN ? THEN excluded.terminal_reason ELSE logical_requests.terminal_reason END,
                  terminal_attempt_id=CASE WHEN ? THEN excluded.terminal_attempt_id ELSE logical_requests.terminal_attempt_id END,
                  completed_ns=CASE WHEN ? THEN excluded.completed_ns ELSE logical_requests.completed_ns END,
                  attempt_count=logical_requests.attempt_count + excluded.attempt_count
                """
            )
            connection.execute(
                statement,
                (
                    operation.request_id,
                    operation.trial_id,
                    operation.phase,
                    operation.source_request_id,
                    operation.session_id,
                    operation.turn_id,
                    operation.outcome if terminal else None,
                    operation.terminal_reason,
                    operation.attempt_id if terminal else None,
                    operation.offered_ns,
                    operation.completed_ns if terminal else None,
                    int(operation.kind is not _LogicalOperationKind.TERMINAL_WITHOUT_ATTEMPT),
                    terminal,
                    terminal,
                    terminal,
                    terminal,
                ),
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
                "UPDATE session_results SET outcome=?, completed_ns=?, turns_started=("
                "SELECT COUNT(DISTINCT turn_id) FROM request_results "
                "WHERE session_id=? AND trial_id=?), turns_completed=?, error_code=? "
                "WHERE session_id=?",
                (
                    outcome,
                    event.monotonic_offset_ns,
                    payload.session_id,
                    event.trial_id,
                    payload.turns_completed,
                    error_code,
                    payload.session_id,
                ),
            )
            connection.execute(
                "INSERT INTO metric_samples(trial_id, request_id, metric, value, formula_version) "
                "VALUES (?, ?, ?, ?, ?)",
                (
                    event.trial_id,
                    payload.session_id,
                    MetricName.SESSION_DURATION_MS.value,
                    (event.monotonic_offset_ns - started[0]) / 1_000_000,
                    FORMULA_VERSION,
                ),
            )


def _distribution(
    connection: sqlite3.Connection, trial_id: str, metric: MetricName
) -> MetricDistribution:
    query, params = persisted_metric_values(metric, trial_id)
    count, mean, square_mean, minimum, maximum = connection.execute(
        f"SELECT COUNT(*), AVG(value), AVG(value*value), MIN(value), MAX(value) FROM ({query})",
        params,
    ).fetchone()
    return MetricDistribution(
        count=count,
        mean=mean,
        std=math.sqrt(max(0.0, square_mean - mean * mean)) if count and mean is not None else None,
        minimum=minimum,
        maximum=maximum,
        p1=_percentile(connection, query, params, count, 1),
        p5=_percentile(connection, query, params, count, 5),
        p10=_percentile(connection, query, params, count, 10),
        p50=_percentile(connection, query, params, count, 50),
        p90=_percentile(connection, query, params, count, 90),
        p95=_percentile(connection, query, params, count, 95),
        p99=_percentile(connection, query, params, count, 99),
        trimmed_mean_10pct=(
            connection.execute(
                f"SELECT AVG(value) FROM (SELECT value FROM ({query}) ORDER BY value LIMIT ? OFFSET ?)",
                (
                    *params,
                    count - 2 * math.floor(count * 0.1),
                    math.floor(count * 0.1),
                ),
            ).fetchone()[0]
            if count
            else None
        ),
    )


def _percentile(
    connection: sqlite3.Connection,
    query: str,
    params: tuple[object, ...],
    count: int,
    percentile: float,
) -> float | None:
    if count == 0:
        return None
    position = (count - 1) * percentile / 100
    lower = math.floor(position)
    upper = math.ceil(position)
    lower_value = _ordered_value(connection, query, params, lower)
    if upper == lower:
        return lower_value
    upper_value = _ordered_value(connection, query, params, upper)
    return lower_value + (upper_value - lower_value) * (position - lower)


def _ordered_value(
    connection: sqlite3.Connection, query: str, params: tuple[object, ...], offset: int
) -> float:
    return connection.execute(
        f"SELECT value FROM ({query}) ORDER BY value LIMIT 1 OFFSET ?",
        (*params, offset),
    ).fetchone()[0]


def _json(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
