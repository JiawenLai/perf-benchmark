from __future__ import annotations

import asyncio
import copyreg
import json
import pickle
import sqlite3
import types
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, replace
from contextlib import asynccontextmanager

from perf_benchmark.core.events import (
    EventEnvelope,
    PermitUnmet,
    RequestAdmissionTerminated,
    RequestCancelled,
    RequestCompleted,
    RequestFailed,
    RequestRetried,
    RunPhase,
    SessionCompleted,
    SessionFailed,
    SessionReady,
    SessionReplaced,
    SessionRunning,
    SessionStarted,
    SessionSupplyExhausted,
    SessionThinking,
)
from perf_benchmark.core.models import MetricName
from perf_benchmark.core.diagnostics import persisted_error, redacted_error, sanitize_persisted
from perf_benchmark.core.errors import PersistenceError
from perf_benchmark.results.formulas import FORMULA_VERSION, request_metric_samples
from perf_benchmark.results.quality_config import OccupancyWindowConfig
from perf_benchmark.results.schema import (
    PROJECTION_CONTRACT_VERSION,
    ResultDatabase,
    canonical_json,
)
from perf_benchmark.results.facts import (
    RunFacts,
    SchedulingFacts,
    SessionRuntimeFacts,
    TrialFacts,
)


copyreg.pickle(types.MappingProxyType, lambda value: (dict, (dict(value),)))


class ResultPersistenceError(PersistenceError, RuntimeError):
    default_code = "result_persistence_error"
    trial_status = "incomplete_persistence"


class FactIngestionBackpressure(ResultPersistenceError):
    default_code = "fact_ingestion_backpressure"


class _FactIngestionLifecycle:
    def __init__(self) -> None:
        self._condition = asyncio.Condition()
        self._closing = False
        self._active = 0

    @asynccontextmanager
    async def admitted(self):
        async with self._condition:
            while self._closing:
                await self._condition.wait()
            self._active += 1
        try:
            yield
        finally:
            async with self._condition:
                self._active -= 1
                if self._closing and self._active == 0:
                    self._condition.notify_all()

    async def begin_close(self) -> None:
        async with self._condition:
            self._closing = True
            try:
                while self._active > 0:
                    await self._condition.wait()
            except asyncio.CancelledError:
                self._closing = False
                self._condition.notify_all()
                raise

    async def finish_close(self) -> None:
        async with self._condition:
            self._closing = False
            self._condition.notify_all()

    async def close_worker(
        self,
        worker: asyncio.Task[None] | None,
        enqueue: Callable[[object | None], Awaitable[asyncio.Task[None]]],
    ) -> asyncio.Task[None] | None:
        if worker is None:
            return None
        await self.begin_close()
        try:
            await asyncio.shield(enqueue(None))
            await asyncio.shield(worker)
        except asyncio.CancelledError:
            await worker
            raise
        return worker if worker.done() and worker.exception() else None


@dataclass(frozen=True, slots=True)
class _PersistedRequestSpec:
    """The request identity fields needed to derive final SQLite facts."""

    attempt_id: str
    request_id: str
    trial_id: str
    source_request_id: str
    session_id: str | None
    turn_id: str | None


@dataclass(frozen=True, slots=True)
class _PersistedRequestResult:
    """Payload-free request measurement retained by the crash-recovery WAL."""

    spec: _PersistedRequestSpec
    outcome: object
    scheduled_offset_ns: int
    started_offset_ns: int
    first_output_offset_ns: int | None
    completed_offset_ns: int
    token_offsets_ns: tuple[int, ...]
    prompt_tokens: int | None
    completion_tokens: int | None
    cached_tokens: int | None
    http_status: int | None
    error_code: str | None
    error_message: str | None
    cancellation_trigger: str | None
    cancellation_chunk_threshold: int | None
    cancellation_time_threshold_ns: int | None
    cancellation_observed_chunks: int | None
    cancellation_elapsed_ns: int | None
    cancellation_propagation_mode: str | None
    retry_of_attempt_id: str | None


INCOMPLETE_WORKER_CRASH = "incomplete_worker_crash"
INCOMPLETE_TARGET_FAILURE = "incomplete_target_failure"
INCOMPLETE_CONFIGURATION = "incomplete_configuration"


class PersistedFactIngestion:
    def __init__(
        self,
        database: ResultDatabase,
        *,
        batch_size: int = 200,
        flush_interval_s: float = 0.2,
        queue_size: int = 1000,
        on_durable_acceptance: Callable[[EventEnvelope], None] | None = None,
    ) -> None:
        if batch_size <= 0 or flush_interval_s <= 0 or queue_size <= 0:
            raise ValueError("fact batch, interval and queue limits must be positive")
        (self.database, self.batch_size, self.flush_interval_s, self.on_durable_acceptance,
         self._wal_capacity, self.queue, self.worker, self._queue_high_water, self._lifecycle_gate) = (
            database, batch_size, flush_interval_s, on_durable_acceptance, queue_size + batch_size,
            asyncio.Queue(queue_size),
            None,
            0,
         _FactIngestionLifecycle(),
        )

    def begin_run(self, run_id: str, *, effective_config: dict, run_facts: RunFacts) -> None:
        if not isinstance(run_facts, RunFacts):
            raise TypeError("run facts must be a RunFacts value")
        with self.database.connect() as connection:
            existing = connection.execute(
                "SELECT status, effective_config_json FROM runs WHERE run_id=?",
                (run_id,),
            ).fetchone()
            if existing is not None:
                raise ValueError(
                    f"run_id {run_id!r} already exists; every run must be a new experiment"
                )
            connection.execute(
                "INSERT INTO runs(run_id, status, effective_config_json, "
                "prepared_dataset_identity, route_facts_json, component_graph_hash, provenance_json, diagnostics_json, "
                "population_json) VALUES (?, 'running', ?, ?, ?, ?, ?, ?, ?)",
                (
                    run_id,
                    canonical_json(sanitize_persisted(effective_config)),
                    run_facts.prepared_dataset_identity,
                    canonical_json(sanitize_persisted(run_facts.route_facts)),
                    run_facts.component_graph_hash,
                    canonical_json(sanitize_persisted(
                        {} if run_facts.provenance is None else run_facts.provenance.as_dict()
                    )),
                    canonical_json(sanitize_persisted(run_facts.diagnostics)),
                    canonical_json(sanitize_persisted(run_facts.population)),
                ),
            )
            for artifact in run_facts.artifacts:
                existing = connection.execute(
                    "SELECT selected_ids_hash FROM run_artifacts "
                    "WHERE run_id=? AND kind=? AND identity=?",
                    (run_id, artifact.kind.value, artifact.identity),
                ).fetchone()
                if existing is None:
                    connection.execute(
                        "INSERT INTO run_artifacts(run_id, kind, identity, selected_ids_hash) "
                        "VALUES (?, ?, ?, ?)",
                        (
                            run_id,
                            artifact.kind.value,
                            artifact.identity,
                            artifact.selected_ids_hash,
                        ),
                    )
                elif existing[0] != artifact.selected_ids_hash:
                    raise ValueError(
                        "conflicting selected ID hash for Run artifact "
                        f"{artifact.kind.value}/{artifact.identity}"
                    )

    def begin_trial(
        self,
        trial_id: str,
        run_id: str,
        *,
        workload_kind: str,
        config: dict,
        trial_facts: TrialFacts,
        projection_policy: dict,
    ) -> None:
        if not isinstance(trial_facts, TrialFacts):
            raise TypeError("trial facts must be a TrialFacts value")
        steady = projection_policy.get("steady") if isinstance(projection_policy, dict) else None
        if not isinstance(steady, dict) or steady.get("kind") != "occupancy_v1":
            raise ValueError("projection policy requires steady kind occupancy_v1")
        if not all(key in steady for key in ("min_occupancy_ratio", "min_duration_s")):
            raise ValueError("steady policy requires occupancy ratio and duration")
        OccupancyWindowConfig.model_validate(steady)
        allocation = trial_facts.allocation
        with self.database.connect() as connection:
            connection.execute(
                "INSERT INTO trials(trial_id, run_id, status, workload_kind, "
                "workload_config_json, projection_policy_json, projection_contract_version, "
                "projection_formula_version, selection_id, prepared_dataset_identity, "
                "prepared_workload_identity, selected_ids_hash, "
                "selection_policy_identity, selection_diagnostics_json, workload_view, context_mode, "
                "turn_shape, selection_policy_json, selection_demand_json, "
                "candidate_token_index_identity, population_json, input_condition_json, "
                "output_tokens, eligible_count, "
                "required_units, allocation_hash, warmup_rank_start, warmup_rank_count, "
                "warmup_ids_hash, measured_rank_start, measured_rank_count, measured_ids_hash) "
                "VALUES (?, ?, 'running', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, "
                "?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    trial_id,
                    run_id,
                    workload_kind,
                    canonical_json(sanitize_persisted(config)),
                    canonical_json(sanitize_persisted(projection_policy)),
                    PROJECTION_CONTRACT_VERSION,
                    FORMULA_VERSION,
                    trial_facts.selection_id,
                    trial_facts.prepared_dataset_identity,
                    trial_facts.prepared_workload_identity,
                    trial_facts.selected_ids_hash,
                    trial_facts.selection_policy_identity,
                    canonical_json(sanitize_persisted(trial_facts.selection_diagnostics)),
                    trial_facts.workload_view,
                    trial_facts.context_mode,
                    trial_facts.turn_shape,
                    canonical_json(sanitize_persisted(trial_facts.selection_policy)),
                    canonical_json(sanitize_persisted(trial_facts.selection_demand)),
                    trial_facts.candidate_token_index_identity,
                    canonical_json(sanitize_persisted(trial_facts.population)),
                    canonical_json(sanitize_persisted(trial_facts.input_condition)),
                    trial_facts.output_tokens,
                    trial_facts.eligible_count,
                    trial_facts.required_units,
                    allocation.allocation_hash,
                    allocation.warmup_rank_start,
                    allocation.warmup_rank_count,
                    allocation.warmup_ids_hash,
                    allocation.measured_rank_start,
                    allocation.measured_rank_count,
                    allocation.measured_ids_hash,
                ),
            )

    def record_session_runtime(self, trial_id: str, *, facts: SessionRuntimeFacts) -> None:
        if not isinstance(facts, SessionRuntimeFacts):
            raise TypeError("session runtime facts must be a SessionRuntimeFacts value")
        with self.database.connect() as connection:
            stored = connection.execute(
                "INSERT INTO session_runtime_facts(trial_id, trial_session_supply, "
                "active_session_capacity, supply_exhausted, capacity_shortfall) "
                "SELECT ?, ?, ?, ?, ? WHERE EXISTS ("
                "SELECT 1 FROM trials WHERE trial_id=? AND status='running')",
                (
                    trial_id,
                    facts.trial_session_supply,
                    facts.active_session_capacity,
                    int(facts.supply_exhausted),
                    int(facts.capacity_shortfall),
                    trial_id,
                ),
            ).rowcount
        if stored != 1:
            raise ValueError(f"cannot record Session runtime facts for Trial {trial_id!r}")

    def record_session_supply_exhaustion(
        self,
        trial_id: str,
        *,
        facts: SessionRuntimeFacts,
        offset_ns: int,
    ) -> None:
        if not isinstance(facts, SessionRuntimeFacts):
            raise TypeError("session runtime facts must be a SessionRuntimeFacts value")
        if offset_ns < 0:
            raise ValueError("session supply exhaustion offset must not be negative")
        with self.database.connect() as connection:
            stored = connection.execute(
                "INSERT INTO session_lifecycle_facts("
                "event_id, session_id, trial_id, phase, kind, turn_id, offset_ns, detail_json"
                ") SELECT ?, NULL, ?, 'steady', 'supply_exhausted', NULL, ?, ? "
                "WHERE EXISTS (SELECT 1 FROM trials WHERE trial_id=? AND status='running')",
                (
                    f"{trial_id}:session-supply-exhausted",
                    trial_id,
                    offset_ns,
                    canonical_json(
                        {
                            "trial_session_supply": facts.trial_session_supply,
                            "active_session_capacity": facts.active_session_capacity,
                            "capacity_shortfall": facts.capacity_shortfall,
                        }
                    ),
                    trial_id,
                ),
            ).rowcount
        if stored != 1:
            raise ValueError(f"cannot record Session supply exhaustion for Trial {trial_id!r}")

    def record_trial_scheduling(
        self,
        trial_id: str,
        *,
        scheduling_facts: SchedulingFacts,
    ) -> None:
        if not isinstance(scheduling_facts, SchedulingFacts):
            raise TypeError("scheduling facts must be a SchedulingFacts value")
        with self.database.connect() as connection:
            stored = connection.execute(
                "INSERT INTO scheduling_facts(trial_id, execution, contract_version, "
                "policy_json, policy_hash) "
                "SELECT ?, ?, ?, ?, ? WHERE EXISTS ("
                "SELECT 1 FROM trials WHERE trial_id=? AND status='running')",
                (
                    trial_id,
                    scheduling_facts.execution.value,
                    scheduling_facts.contract_version,
                    canonical_json(sanitize_persisted(scheduling_facts.policy)),
                    scheduling_facts.policy_hash,
                    trial_id,
                ),
            ).rowcount
            if stored != 1:
                raise ValueError(f"cannot record scheduling facts for Trial {trial_id!r}")

    def record_measured_bounds(self, trial_id: str, start_ns: int, end_ns: int) -> None:
        if start_ns < 0 or end_ns <= start_ns:
            raise ValueError("measured phase bounds must be ordered non-negative offsets")
        with self.database.connect() as connection:
            updated = connection.execute(
                "UPDATE trials SET measured_start_ns=?, measured_end_ns=? "
                "WHERE trial_id=? AND status='running'",
                (start_ns, end_ns, trial_id),
            ).rowcount
        if updated != 1:
            raise ValueError(f"cannot record measured bounds for Trial {trial_id!r}")

    def complete_trial(self, trial_id: str, *, diagnostics: dict[str, object]) -> None:
        with self.database.connect() as connection:
            updated = connection.execute(
                "UPDATE trials SET status='completed', diagnostics_json=?, "
                "completed_at=CURRENT_TIMESTAMP WHERE trial_id=? AND status='running'",
                (canonical_json(diagnostics), trial_id),
            ).rowcount
        if updated != 1:
            raise ValueError(f"cannot complete Trial {trial_id!r}")

    def interrupt_run(
        self,
        run_id: str,
        error: BaseException,
        *,
        termination_kind: str = "tool_crash",
    ) -> None:
        with self.database.connect() as connection:
            # A worker can disappear between two event batches. Facts already
            # accepted into SQLite remain authoritative, while every Trial
            # still running is permanently sealed as incomplete.
            trial_status = {
                "target_failure": INCOMPLETE_TARGET_FAILURE,
                "configuration_failure": INCOMPLETE_CONFIGURATION,
            }.get(termination_kind, INCOMPLETE_WORKER_CRASH)
            connection.execute(
                "UPDATE trials SET status=?, completed_at=CURRENT_TIMESTAMP, "
                "error=COALESCE(error, ?) WHERE run_id=? AND status='running'",
                (trial_status, persisted_error(error), run_id),
            )
            connection.execute(
                "UPDATE runs SET status='interrupted', completed_at=CURRENT_TIMESTAMP, error=?, "
                "diagnostics_json=json_patch(COALESCE(diagnostics_json, '{}'), ?) "
                "WHERE run_id=?",
                (persisted_error(error), canonical_json({"termination_kind": termination_kind}), run_id),
            )

    def mark_worker_crash(self, run_id: str, error: BaseException) -> None:
        self.interrupt_run(run_id, error, termination_kind="tool_crash")

    def fail_trial(
        self,
        trial_id: str,
        error: BaseException,
        *,
        diagnostics: dict[str, object] | None = None,
    ) -> None:
        with self.database.connect() as connection:
            connection.execute(
                "UPDATE trials SET status=?1, completed_at=CURRENT_TIMESTAMP, error=?2, "
                "diagnostics_json=CASE WHEN ?3 IS NULL THEN diagnostics_json "
                "ELSE json_patch(COALESCE(diagnostics_json, '{}'), ?3) END "
                "WHERE trial_id=?4",
                (
                    getattr(error, "trial_status", "failed"),
                    persisted_error(error),
                    canonical_json(sanitize_persisted(diagnostics)) if diagnostics else None,
                    trial_id,
                ),
            )

    async def start(self) -> None:
        if self.worker is not None:
            raise RuntimeError("fact ingestion already started")
        self.worker = asyncio.create_task(self._write_events())
        # Re-queue accepted events that were left in the WAL by a prior
        # process. The worker drains them in sequence order.
        pending = await asyncio.to_thread(_read_pending_wal, self.database)
        for event in pending:
            await self._enqueue(event)

    @property
    def queue_high_water(self) -> int:
        return self._queue_high_water

    async def ingest(self, event: EventEnvelope) -> None:
        if not isinstance(
            event.payload,
            (
                RequestCompleted,
                RequestFailed,
                RequestCancelled,
                RequestRetried,
                RequestAdmissionTerminated,
                PermitUnmet,
                SessionStarted,
                SessionReady,
                SessionRunning,
                SessionThinking,
                SessionCompleted,
                SessionFailed,
                SessionReplaced,
                SessionSupplyExhausted,
            ),
        ):
            return
        async with self._lifecycle_gate.admitted():
            worker = self.worker
            if worker is None:
                raise RuntimeError("fact ingestion is not started")
            while True:
                try:
                    accepted = await asyncio.to_thread(
                        _append_wal,
                        self.database,
                        _persisted_event(event),
                        self._wal_capacity,
                    )
                    break
                except FactIngestionBackpressure:
                    # WAL saturation is explicit backpressure: wait for the
                    # writer to commit a batch, then retry this event.
                    if worker.done():
                        raise worker.exception() or RuntimeError("fact ingestion worker stopped")
                await asyncio.sleep(self.flush_interval_s)
            if not accepted:
                return
            if self.on_durable_acceptance is not None:
                self.on_durable_acceptance(event)
            await self._enqueue(_persisted_event(event), worker=worker)
            # Let the writer drain a completed batch before the next producer
            # reserves another WAL slot. This preserves bounded acceptance
            # without starving the durable writer under bursty publishers.

    async def flush(self) -> None:
        await self.close()
        await self.start()

    async def close(self) -> None:
        worker = self.worker
        try:
            self.worker = await self._lifecycle_gate.close_worker(
                worker, lambda item: self._enqueue(item, worker=worker)
            )
        except asyncio.CancelledError:
            self.worker = worker if worker is not None and worker.done() and worker.exception() else None
            raise
        finally:
            await asyncio.shield(self._lifecycle_gate.finish_close())

    async def _enqueue(
        self,
        item: EventEnvelope | None,
        *,
        worker: asyncio.Task[None] | None = None,
    ) -> asyncio.Task[None]:
        worker = self.worker if worker is None else worker
        if worker is None:
            raise RuntimeError("fact ingestion is not started")
        while not worker.done():
            try:
                await asyncio.wait_for(self.queue.put(item), timeout=self.flush_interval_s)
            except asyncio.TimeoutError:
                continue
            self._queue_high_water = max(self._queue_high_water, self.queue.qsize())
            if not worker.done() or (item is None and worker.exception() is None):
                return worker
        raise worker.exception() or RuntimeError("fact writer stopped")

    async def _write_events(self) -> None:
        batch: list[EventEnvelope] = []

        async def commit() -> None:
            if not batch:
                return
            try:
                await asyncio.to_thread(_write_batch, self.database, batch)
            except Exception as error:
                raise ResultPersistenceError(str(error)) from error
            batch.clear()

        try:
            while True:
                try:
                    item = await asyncio.wait_for(self.queue.get(), timeout=self.flush_interval_s)
                except asyncio.TimeoutError:
                    await commit()
                    continue
                self.queue.task_done()
                if isinstance(item, EventEnvelope):
                    batch.append(item)
                    if len(batch) >= self.batch_size:
                        await commit()
                    continue
                await commit()
                return
        finally:
            batch.clear()
            self.queue = asyncio.Queue(self.queue.maxsize)


def _write_batch(database: ResultDatabase, batch: list[EventEnvelope]) -> None:
    # All fact families commit as one unit. A failure in any writer rolls back
    # the complete batch, keeping the event stream replayable.
    with database.connect() as connection:
        connection.execute("BEGIN IMMEDIATE")
        _write_arrival_facts(connection, batch)
        _write_request_facts(connection, batch)
        _write_session_facts(connection, batch)
        connection.executemany(
            "DELETE FROM fact_wal WHERE event_id=?",
            ((event.event_id,) for event in batch),
        )


def _append_wal(
    database: ResultDatabase,
    event: EventEnvelope,
    capacity: int,
) -> bool:
    event = _persisted_event(event)
    payload = sqlite3.Binary(pickle.dumps(event, protocol=pickle.HIGHEST_PROTOCOL))
    with database.connect() as connection:
        # Acceptance is the recovery point: force this small transaction to
        # the SQLite WAL before exposing the event to the online queue.
        connection.execute("PRAGMA synchronous=FULL")
        connection.execute("BEGIN IMMEDIATE")
        inserted = connection.execute(
            "INSERT OR IGNORE INTO fact_event_ids(event_id) VALUES (?)",
            (event.event_id,),
        ).rowcount
        if inserted != 1:
            return False
        pending = connection.execute("SELECT COUNT(*) FROM fact_wal").fetchone()[0]
        if pending >= capacity:
            raise FactIngestionBackpressure(
                f"fact WAL capacity {capacity} reached; ingestion is applying backpressure"
            )
        connection.execute(
            "INSERT INTO fact_wal(event_id, sequence, payload) VALUES (?, ?, ?)",
            (event.event_id, event.sequence, payload),
        )
    return True


def _persisted_event(event: EventEnvelope) -> EventEnvelope:
    """Keep recovery events limited to fields needed by result fact writers."""

    payload = event.payload
    if isinstance(payload, (RequestCompleted, RequestFailed, RequestCancelled)):
        result = payload.result
        spec = result.spec
        result = _PersistedRequestResult(
            spec=_PersistedRequestSpec(
                attempt_id=spec.attempt_id,
                request_id=spec.request_id,
                trial_id=spec.trial_id,
                source_request_id=spec.source_request_id,
                session_id=spec.session_id,
                turn_id=spec.turn_id,
            ),
            outcome=result.outcome,
            scheduled_offset_ns=result.scheduled_offset_ns,
            started_offset_ns=result.started_offset_ns,
            first_output_offset_ns=result.first_output_offset_ns,
            completed_offset_ns=result.completed_offset_ns,
            token_offsets_ns=result.token_offsets_ns,
            prompt_tokens=result.prompt_tokens,
            completion_tokens=result.completion_tokens,
            cached_tokens=result.cached_tokens,
            http_status=result.http_status,
            error_code=result.error_code,
            error_message=(
                redacted_error(RuntimeError(result.error_message)) if result.error_message else None
            ),
            cancellation_trigger=result.cancellation_trigger,
            cancellation_chunk_threshold=result.cancellation_chunk_threshold,
            cancellation_time_threshold_ns=result.cancellation_time_threshold_ns,
            cancellation_observed_chunks=result.cancellation_observed_chunks,
            cancellation_elapsed_ns=result.cancellation_elapsed_ns,
            cancellation_propagation_mode=result.cancellation_propagation_mode,
            retry_of_attempt_id=result.retry_of_attempt_id,
        )
        payload = replace(payload, result=result)
    return event._replace(payload=payload)


def _read_pending_wal(database: ResultDatabase) -> list[EventEnvelope]:
    with database.connect() as connection:
        rows = connection.execute(
            "SELECT payload FROM fact_wal ORDER BY sequence, event_id"
        ).fetchall()
    return [pickle.loads(row[0]) for row in rows]


def _write_arrival_facts(connection: sqlite3.Connection, events: list[EventEnvelope]) -> None:
    rows = [
        (
            event.event_id,
            event.trial_id,
            event.phase.value,
            "unmet_permit",
            event.payload.due_offset_ns,
            event.payload.reason,
        )
        for event in events
        if isinstance(event.payload, PermitUnmet)
    ]
    connection.executemany(
        "INSERT INTO arrival_facts(event_id, trial_id, phase, kind, due_offset_ns, reason) "
        "VALUES (?, ?, ?, ?, ?, ?)",
        rows,
    )


def _write_request_facts(connection: sqlite3.Connection, events: list[EventEnvelope]) -> None:
    request_rows = []
    logical_request_events = []
    metric_rows = []
    last_attempt_by_request = {}
    for event in events:
        payload = event.payload
        if isinstance(payload, PermitUnmet) or isinstance(
            payload,
            (
                SessionStarted,
                SessionReady,
                SessionRunning,
                SessionThinking,
                SessionCompleted,
                SessionFailed,
                SessionReplaced,
                SessionSupplyExhausted,
            ),
        ):
            continue
        if isinstance(payload, RequestRetried):
            logical_request_events.append(event)
            continue
        if isinstance(payload, RequestAdmissionTerminated):
            logical_request_events.append(event)
            continue
        result = payload.result
        if result.retry_of_attempt_id is None:
            previous_attempt = last_attempt_by_request.get(result.spec.request_id)
            if previous_attempt is None:
                previous = connection.execute(
                    "SELECT attempt_id FROM request_results "
                    "WHERE trial_id=? AND request_id=? ORDER BY rowid DESC LIMIT 1",
                    (result.spec.trial_id, result.spec.request_id),
                ).fetchone()
                previous_attempt = None if previous is None else previous[0]
            if previous_attempt is not None:
                result = replace(result, retry_of_attempt_id=previous_attempt)
        spec = result.spec
        last_attempt_by_request[spec.request_id] = spec.attempt_id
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
                redacted_error(RuntimeError(result.error_message))
                if result.error_message
                else None,
                result.cancellation_trigger,
                result.cancellation_chunk_threshold,
                result.cancellation_time_threshold_ns,
                result.cancellation_observed_chunks,
                result.cancellation_elapsed_ns,
                result.cancellation_propagation_mode,
                result.retry_of_attempt_id,
            )
        )
        logical_request_events.append(event)
        if event.phase is not RunPhase.WARMUP:
            metric_rows.extend(
                (spec.trial_id, spec.attempt_id, metric, value, FORMULA_VERSION)
                for metric, value in request_metric_samples(result)
                if metric is not MetricName.ITL_MS
            )

    connection.executemany(
        "INSERT INTO request_results("
        "attempt_id, request_id, trial_id, phase, source_request_id, session_id, turn_id, "
        "outcome, scheduled_ns, started_ns, first_output_ns, completed_ns, "
        "token_offsets_json, itl_ns_json, prompt_tokens, completion_tokens, cached_tokens, "
        "http_status, error_code, error_message, cancellation_trigger, "
        "cancellation_chunk_threshold, cancellation_time_threshold_ns, "
        "cancellation_observed_chunks, cancellation_elapsed_ns, "
        "cancellation_propagation_mode, retry_of_attempt_id"
        ") VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        request_rows,
    )
    for event in logical_request_events:
        payload = event.payload
        if isinstance(payload, RequestRetried):
            connection.execute(
                "UPDATE logical_requests SET retry_count=retry_count+1 WHERE request_id=?",
                (payload.request_id,),
            )
            continue
        result = getattr(payload, "result", None)
        spec = result.spec if result is not None else None
        terminal = result is None or payload.logical_terminal
        connection.execute(
            "INSERT INTO logical_requests("
            "request_id, trial_id, phase, source_request_id, session_id, turn_id, outcome, "
            "terminal_reason, terminal_attempt_id, offered_ns, completed_ns, attempt_count"
            ") VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
            "ON CONFLICT(request_id) DO UPDATE SET "
            "outcome=CASE WHEN ? THEN excluded.outcome ELSE logical_requests.outcome END, "
            "terminal_reason=CASE WHEN ? THEN excluded.terminal_reason "
            "ELSE logical_requests.terminal_reason END, "
            "terminal_attempt_id=CASE WHEN ? THEN excluded.terminal_attempt_id "
            "ELSE logical_requests.terminal_attempt_id END, "
            "completed_ns=CASE WHEN ? THEN excluded.completed_ns "
            "ELSE logical_requests.completed_ns END, "
            "attempt_count=logical_requests.attempt_count + excluded.attempt_count",
            (
                payload.request_id,
                event.trial_id,
                event.phase.value,
                spec.source_request_id if spec is not None else payload.source_request_id,
                spec.session_id if spec is not None else None,
                spec.turn_id if spec is not None else None,
                (result.outcome if result is not None else payload.outcome).value
                if terminal
                else None,
                payload.reason if result is None else None,
                spec.attempt_id if terminal and spec is not None else None,
                result.scheduled_offset_ns if result is not None else event.monotonic_offset_ns,
                (result.completed_offset_ns if result is not None else event.monotonic_offset_ns)
                if terminal
                else None,
                int(result is not None),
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


def _write_session_facts(connection: sqlite3.Connection, events: list[EventEnvelope]) -> None:
    for event in events:
        payload = event.payload
        if not isinstance(
            payload,
            (
                SessionStarted,
                SessionReady,
                SessionRunning,
                SessionThinking,
                SessionCompleted,
                SessionFailed,
                SessionReplaced,
                SessionSupplyExhausted,
            ),
        ):
            continue
        lifecycle = _session_lifecycle_row(event)
        connection.execute(
            "INSERT INTO session_lifecycle_facts(event_id, session_id, trial_id, phase, "
            "kind, turn_id, offset_ns, detail_json) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            lifecycle,
        )
        if isinstance(
            payload,
            (
                SessionReady,
                SessionRunning,
                SessionThinking,
                SessionReplaced,
                SessionSupplyExhausted,
            ),
        ):
            continue
        if isinstance(payload, SessionStarted):
            connection.execute(
                "INSERT INTO session_results("
                "session_id, trial_id, phase, source_unit_id, started_ns"
                ") VALUES (?, ?, ?, ?, ?)",
                (
                    payload.session_id,
                    event.trial_id,
                    event.phase.value,
                    payload.source_unit_id,
                    event.monotonic_offset_ns,
                ),
            )
            if payload.expected_turns is not None and event.phase is not RunPhase.WARMUP:
                connection.execute(
                    "INSERT INTO metric_points("
                    "trial_id, scope, scope_id, window, metric, statistic, value, unit, formula_version"
                    ") VALUES (?, 'session', ?, 'overall', 'session_expected_turns', 'value', ?, 'turns', 'event-v1')",
                    (
                        event.trial_id,
                        payload.session_id,
                        payload.expected_turns,
                    ),
                )
            continue
        expected = connection.execute(
            "SELECT value FROM metric_points WHERE trial_id=? AND scope='session' "
            "AND scope_id=? AND metric='session_expected_turns' "
            "AND statistic='value' AND formula_version='event-v1'",
            (event.trial_id, payload.session_id),
        ).fetchone()
        completed_as_planned = isinstance(payload, SessionCompleted) and (
            expected is None or payload.turns_completed == int(expected[0])
        )
        outcome = "success" if completed_as_planned else "failed"
        error_code = (
            payload.error_code
            if isinstance(payload, SessionFailed)
            else None
            if completed_as_planned
            else "incomplete_turns"
        )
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
        if event.phase is RunPhase.WARMUP:
            continue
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


def _session_lifecycle_row(event: EventEnvelope) -> tuple[object, ...]:
    payload = event.payload
    if isinstance(payload, SessionStarted):
        kind, turn_id, detail = (
            "active_admission",
            None,
            {"source_unit_id": payload.source_unit_id, "expected_turns": payload.expected_turns},
        )
    elif isinstance(payload, SessionReady):
        kind, turn_id, detail = "turn_dispatch_ready", payload.turn_id, {}
    elif isinstance(payload, SessionRunning):
        kind, turn_id, detail = "running", payload.turn_id, {}
    elif isinstance(payload, SessionThinking):
        kind, turn_id, detail = "waiting", None, {"ready_at_ns": payload.ready_at_ns}
    elif isinstance(payload, SessionCompleted):
        kind, turn_id, detail = "completed", None, {"turns_completed": payload.turns_completed}
    elif isinstance(payload, SessionFailed):
        kind, turn_id, detail = (
            "failed",
            None,
            {"turns_completed": payload.turns_completed, "error_code": payload.error_code},
        )
    elif isinstance(payload, SessionReplaced):
        kind, turn_id, detail = "replacement", None, {"replaced_session_id": payload.replaced_session_id}
    elif isinstance(payload, SessionSupplyExhausted):
        kind, turn_id, detail = (
            "supply_exhausted",
            None,
            {
                "trial_session_supply": payload.trial_session_supply,
                "active_session_capacity": payload.active_session_capacity,
                "capacity_shortfall": payload.capacity_shortfall,
            },
        )
    else:  # pragma: no cover - guarded by caller
        raise TypeError("unsupported Session lifecycle event")
    return (
        event.event_id,
        getattr(payload, "session_id", None),
        event.trial_id,
        event.phase.value,
        kind,
        turn_id,
        event.monotonic_offset_ns,
        canonical_json(sanitize_persisted(detail)),
    )
