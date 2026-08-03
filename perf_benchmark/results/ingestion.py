from __future__ import annotations

import asyncio
import json
import sqlite3
from enum import Enum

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
    SessionStarted,
)
from perf_benchmark.core.models import MetricName
from perf_benchmark.results.formulas import FORMULA_VERSION, request_metric_samples
from perf_benchmark.redaction import redact_diagnostic
from perf_benchmark.results.schema import (
    PROJECTION_CONTRACT_VERSION,
    ResultDatabase,
    canonical_json,
)


class SchedulingExecution(str, Enum):
    MEASURED = "measured"
    REQUEST_WARMUP = "request"
    FIRST_TURN_WARMUP = "first-turn"


class ResultPersistenceError(RuntimeError):
    trial_status = "incomplete_persistence"


class PersistedFactIngestion:
    def __init__(
        self,
        database: ResultDatabase,
        *,
        batch_size: int = 200,
        flush_interval_s: float = 0.2,
        queue_size: int = 1000,
        secret_values: tuple[str, ...] = (),
    ) -> None:
        if batch_size <= 0 or flush_interval_s <= 0 or queue_size <= 0:
            raise ValueError("fact batch, interval and queue limits must be positive")
        self.database, self.batch_size, self.flush_interval_s, self.secret_values = (
            database,
            batch_size,
            flush_interval_s,
            secret_values,
        )
        self.queue, self.worker, self._queue_high_water, self._lifecycle_lock = (
            asyncio.Queue(queue_size),
            None,
            0,
            asyncio.Lock(),
        )

    def begin_run(
        self, run_id: str, *, effective_config: dict, manifest: dict, resume: bool = False
    ) -> None:
        with self.database.connect() as connection:
            existing = connection.execute(
                "SELECT status, effective_config_json, manifest_json FROM runs WHERE run_id=?",
                (run_id,),
            ).fetchone()
            if existing is not None:
                if not resume:
                    raise ValueError(
                        f"run_id {run_id!r} already exists; use explicit resume to continue it"
                    )
                previous_manifest = json.loads(existing[2])
                if _resume_identity(previous_manifest) != _resume_identity(manifest):
                    raise ValueError(
                        "resume manifest mismatch: execution config, prepared snapshot, dataset, "
                        "selection, component graph, trial plugins, or formula policy differ"
                    )
                if existing[0] not in {"running", "failed", "completed"}:
                    raise ValueError(f"run {run_id!r} has non-resumable status {existing[0]!r}")
                connection.execute(
                    "UPDATE runs SET status='running', completed_at=NULL, error=NULL WHERE run_id=?",
                    (run_id,),
                )
                return
            connection.execute(
                "INSERT INTO runs(run_id, status, effective_config_json, manifest_json) "
                "VALUES (?, 'running', ?, ?)",
                (run_id, canonical_json(effective_config), canonical_json(manifest)),
            )

    def trial_statuses(self, run_id: str) -> dict[str, str]:
        with self.database.connect() as connection:
            return dict(
                connection.execute(
                    "SELECT trial_id, status FROM trials WHERE run_id=?", (run_id,)
                )
            )

    def begin_trial(
        self,
        trial_id: str,
        run_id: str,
        *,
        workload_kind: str,
        config: dict,
        selection: dict | None = None,
        projection_policy: dict | None = None,
    ) -> None:
        with self.database.connect() as connection:
            connection.execute(
                "INSERT INTO trials(trial_id, run_id, status, workload_kind, "
                "workload_config_json, projection_policy_json, projection_contract_version, "
                "projection_formula_version, selection_manifest_json) "
                "VALUES (?, ?, 'running', ?, ?, ?, ?, ?, ?)",
                (
                    trial_id,
                    run_id,
                    workload_kind,
                    canonical_json(config),
                    canonical_json(projection_policy or {}),
                    PROJECTION_CONTRACT_VERSION,
                    FORMULA_VERSION,
                    canonical_json(selection) if selection else None,
                ),
            )
            row = connection.execute(
                "SELECT manifest_json FROM runs WHERE run_id=?", (run_id,)
            ).fetchone()
            if row is None:
                raise ValueError(f"unknown run: {run_id}")
            manifest = json.loads(row[0])
            if selection is not None and "allocation_hash" in selection:
                manifest.setdefault("allocation", {})[trial_id] = selection
                connection.execute(
                    "UPDATE runs SET manifest_json=? WHERE run_id=?",
                    (canonical_json(manifest), run_id),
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
        with self.database.connect() as connection:
            row = connection.execute(
                "SELECT manifest_json FROM runs WHERE run_id=?", (run_id,)
            ).fetchone()
            if row is None:
                raise ValueError(f"unknown run: {run_id}")
            manifest = json.loads(row[0])
            trial = manifest.setdefault("scheduling", {}).setdefault(trial_id, {})
            if execution is SchedulingExecution.MEASURED:
                trial[execution.value] = policy_manifest
            else:
                trial.setdefault("warmup", []).append({"kind": execution.value, **policy_manifest})
            connection.execute(
                "UPDATE runs SET manifest_json=? WHERE run_id=?",
                (canonical_json(manifest), run_id),
            )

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

    def fail_run(self, run_id: str, error: BaseException) -> None:
        with self.database.connect() as connection:
            connection.execute(
                "UPDATE runs SET status='failed', completed_at=CURRENT_TIMESTAMP, error=? "
                "WHERE run_id=?",
                (redact_diagnostic(str(error), self.secret_values), run_id),
            )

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
                    redact_diagnostic(str(error), self.secret_values),
                    canonical_json(diagnostics) if diagnostics else None,
                    trial_id,
                ),
            )

    async def start(self) -> None:
        if self.worker is not None:
            raise RuntimeError("fact ingestion already started")
        self.worker = asyncio.create_task(self._write_events())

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
                SessionCompleted,
                SessionFailed,
            ),
        ):
            return
        self._queue_high_water = max(
            self._queue_high_water, min(self.queue.maxsize, self.queue.qsize() + 1)
        )
        async with self._lifecycle_lock:
            await self._enqueue(event)

    async def flush(self) -> None:
        await self.close()
        await self.start()

    async def close(self) -> None:
        async with self._lifecycle_lock:
            if (worker := self.worker) is None:
                return
            try:
                await asyncio.shield(self._enqueue(None))
                await asyncio.shield(worker)
            except asyncio.CancelledError:
                await worker
                raise
            finally:
                self.worker = worker if worker.done() and worker.exception() else None

    async def _enqueue(self, item: EventEnvelope | None) -> asyncio.Task[None]:
        worker = self.worker
        if worker is None:
            raise RuntimeError("fact ingestion is not started")
        while not worker.done():
            try:
                await asyncio.wait_for(self.queue.put(item), timeout=self.flush_interval_s)
            except asyncio.TimeoutError:
                continue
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
        _write_arrival_facts(connection, batch)
        _write_request_facts(connection, batch)
        _write_session_facts(connection, batch)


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
    for event in events:
        payload = event.payload
        if isinstance(payload, PermitUnmet) or isinstance(
            payload, (SessionStarted, SessionCompleted, SessionFailed)
        ):
            continue
        if isinstance(payload, RequestRetried):
            logical_request_events.append(event)
            continue
        if isinstance(payload, RequestAdmissionTerminated):
            logical_request_events.append(event)
            continue
        result = payload.result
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
        "http_status, error_code, error_message"
        ") VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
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
        if not isinstance(payload, (SessionStarted, SessionCompleted, SessionFailed)):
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
        completed_as_planned = (
            isinstance(payload, SessionCompleted)
            and (expected is None or payload.turns_completed == int(expected[0]))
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


def _resume_identity(manifest: dict) -> dict:
    dataset = manifest.get("dataset") or {}
    selection = manifest.get("selection") or {}
    selection_identity = sorted(
        (
            item.get("config_json"),
            item.get("selected_count"),
            item.get("selected_ids_hash"),
            item.get("plugin_bindings"),
        )
        for item in selection.values()
    )
    return {
        "execution_config_hash": manifest.get("execution_config_hash"),
        "snapshot_id": manifest.get("snapshot_id"),
        "dataset": {
            key: dataset.get(key)
            for key in (
                "source_hash", "reader_name", "adapter_name", "builder_name",
                "plugin_versions", "plugin_bindings", "raw_count", "unit_count"
            )
        },
        "selection": selection_identity,
        "component_graph_hash": manifest.get("component_graph_hash"),
        "trial_plugins": manifest.get("trial_plugins"),
        "scheduling_contract_version": manifest.get("scheduling_contract_version"),
        "projection_contract_version": manifest.get("projection_contract_version"),
        "projection_formula_version": manifest.get("projection_formula_version"),
        "tool_version": (manifest.get("runtime") or {}).get("tool_version"),
    }
