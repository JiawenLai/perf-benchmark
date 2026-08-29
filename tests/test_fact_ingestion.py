from __future__ import annotations

from result_facts_support import STEADY_POLICY, run_facts, trial_facts
from perf_benchmark.results.facts import SchedulingFacts, SchedulingExecution

import sqlite3
import asyncio
import threading
from dataclasses import replace
from itertools import count
from pathlib import Path

import pytest

from perf_benchmark.core.events import (
    PermitUnmet,
    RequestCompleted,
    RequestFailed,
    RequestRetried,
    RunPhase,
    SessionCompleted,
    SessionReady,
    SessionReplaced,
    SessionRunning,
    SessionStarted,
    SessionSupplyExhausted,
    SessionThinking,
)
from perf_benchmark.core.models import ChatInput, Message
from perf_benchmark.core.runtime import RequestOutcome, RequestResult, RequestSpec
from perf_benchmark.engine.support.events import EventPublisher
from perf_benchmark.results import ingestion as ingestion_module
from perf_benchmark.results.schema import CURRENT_SCHEMA_VERSION, SCHEMA_ID, ResultDatabase
from perf_benchmark.results.ingestion import (
    PersistedFactIngestion,
    ResultPersistenceError,
    _append_wal,
)
from perf_benchmark.results.facts import SessionRuntimeFacts
from perf_benchmark.results.run_projection import complete_run_projection


def _result(request_id: str, attempt_id: str, outcome: RequestOutcome) -> RequestResult:
    spec = RequestSpec(
        run_id="run",
        trial_id="trial",
        request_id=request_id,
        attempt_id=attempt_id,
        source_request_id="source-1",
        session_id="session-1",
        turn_id="turn-1",
        input=ChatInput(messages=(Message("user", "private prompt"),)),
        max_output_tokens=2,
    )
    return RequestResult(
        spec=spec,
        outcome=outcome,
        scheduled_offset_ns=100,
        started_offset_ns=110,
        first_output_offset_ns=120 if outcome is RequestOutcome.SUCCESS else None,
        completed_offset_ns=150,
        token_offsets_ns=(120, 140) if outcome is RequestOutcome.SUCCESS else (),
        prompt_tokens=3,
        completion_tokens=2 if outcome is RequestOutcome.SUCCESS else 0,
        cached_tokens=1 if outcome is RequestOutcome.SUCCESS else None,
        error_code=None if outcome is RequestOutcome.SUCCESS else "server_error",
    )


def test_lifecycle_and_scheduling_use_canonical_result_database(tmp_path: Path) -> None:
    path = tmp_path / "facts.db"
    database = ResultDatabase(path)
    facts = PersistedFactIngestion(database)

    facts.begin_run("completed-run", effective_config={"seed": 7}, run_facts=run_facts())
    facts.begin_trial(
        "failed-trial",
        "completed-run",
        workload_kind="request-rate",
        config={"request_rate": 2},
        projection_policy={"steady": STEADY_POLICY},
        trial_facts=trial_facts(selection_id="selection-1"),
    )
    facts.record_trial_scheduling(
        "failed-trial",
        scheduling_facts=SchedulingFacts(
            SchedulingExecution.MEASURED, "2", {"scheduling_contract_version": "2", "seed": 7}
        ),
    )
    facts.fail_trial("failed-trial", RuntimeError("engine stopped"))
    with pytest.raises(RuntimeError, match="incomplete trials"):
        complete_run_projection(database, "completed-run")

    facts.begin_run("interrupted-run", effective_config={}, run_facts=run_facts())
    facts.interrupt_run("interrupted-run", ValueError("invalid trial"))

    with database.connect() as connection:
        runs = connection.execute(
            "SELECT run_id, status, error FROM runs ORDER BY run_id"
        ).fetchall()
        trial = connection.execute(
            "SELECT trial_id, run_id, status, workload_kind, workload_config_json, "
            "selection_id, selected_ids_hash, error FROM trials"
        ).fetchone()
        scheduling = connection.execute(
            "SELECT execution, contract_version, policy_json FROM scheduling_facts "
            "WHERE trial_id='failed-trial'"
        ).fetchone()
        schema = connection.execute("SELECT version, schema_id FROM schema_info").fetchone()

    assert runs == [
        (
            "completed-run",
            "interrupted",
            "run contains 1 incomplete Trial(s)",
        ),
        ("interrupted-run", "interrupted", "invalid trial"),
    ]
    assert trial == (
        "failed-trial",
        "completed-run",
        "failed",
        "request-rate",
        '{"request_rate":2}',
        "selection-1",
        "selection-1-ids",
        "engine stopped",
    )
    assert scheduling == ("measured", "2", '{"scheduling_contract_version":"2","seed":7}')
    assert schema == (CURRENT_SCHEMA_VERSION, SCHEMA_ID)


def test_failure_facts_redact_payload_bearing_error_messages(
    tmp_path: Path,
) -> None:
    database = ResultDatabase(tmp_path / "failures.db")
    facts = PersistedFactIngestion(database)
    facts.begin_run("run", effective_config={}, run_facts=run_facts())
    facts.begin_trial(
        "trial", "run", workload_kind="fixed-concurrency", config={}, projection_policy={"steady": STEADY_POLICY}, trial_facts=trial_facts()
    )

    facts.fail_trial("trial", RuntimeError("opaque-credential"))
    facts.interrupt_run("run", RuntimeError("response payload contained private data"))

    with database.connect() as connection:
        run_error = connection.execute("SELECT error FROM runs").fetchone()[0]
        trial_error = connection.execute("SELECT error FROM trials").fetchone()[0]
    assert run_error == "RuntimeError (details redacted)"
    assert trial_error == "RuntimeError (details redacted)"


def test_begin_run_rejects_reusing_an_existing_run_id(tmp_path: Path) -> None:
    facts = PersistedFactIngestion(ResultDatabase(tmp_path / "runs.db"))
    facts.begin_run("run", effective_config={}, run_facts=run_facts())

    with pytest.raises(ValueError, match="every run must be a new experiment"):
        facts.begin_run("run", effective_config={}, run_facts=run_facts())


def test_result_database_rejects_noncanonical_schema_without_mutating_it(
    tmp_path: Path,
) -> None:
    path = tmp_path / "other.db"
    with sqlite3.connect(path) as connection:
        connection.execute("CREATE TABLE other_fact(value TEXT)")
        connection.execute("INSERT INTO other_fact VALUES ('preserve')")

    try:
        ResultDatabase(path)
    except RuntimeError as error:
        assert "incompatible result database" in str(error)
    else:
        raise AssertionError("noncanonical schema was accepted")

    with sqlite3.connect(path) as connection:
        assert connection.execute("SELECT value FROM other_fact").fetchall() == [("preserve",)]


def test_fact_wal_strips_request_input_and_response_payloads(tmp_path: Path) -> None:
    database = ResultDatabase(tmp_path / "payload-free-wal.db")
    result = _result("request", "attempt", RequestOutcome.SUCCESS)
    result = replace(result, generated_text="private response")
    event = EventPublisher(lambda _event: None).publish

    async def append() -> None:
        envelope = await event("run", "trial", RequestCompleted("request", result))
        assert _append_wal(database, envelope, capacity=1)

    asyncio.run(append())
    with database.connect() as connection:
        raw = connection.execute("SELECT payload FROM fact_wal").fetchone()[0]
    assert b"private prompt" not in raw
    assert b"private response" not in raw


def test_session_supply_exhaustion_is_persisted_after_event_ingestion_closes(tmp_path: Path) -> None:
    database = ResultDatabase(tmp_path / "session-supply.db")
    facts = PersistedFactIngestion(database)
    facts.begin_run("run", effective_config={}, run_facts=run_facts())
    facts.begin_trial(
        "trial",
        "run",
        workload_kind="fixed-active-sessions",
        config={},
        projection_policy={"steady": STEADY_POLICY},
        trial_facts=trial_facts(),
    )
    facts.record_session_supply_exhaustion(
        "trial",
        facts=SessionRuntimeFacts(1, 2, True, True),
        offset_ns=150,
    )
    with database.connect() as connection:
        row = connection.execute(
            "SELECT session_id, phase, kind, offset_ns, detail_json "
            "FROM session_lifecycle_facts"
        ).fetchone()
    assert row == (
        None,
        "steady",
        "supply_exhausted",
        150,
        '{"active_session_capacity":2,"capacity_shortfall":true,"trial_session_supply":1}',
    )


@pytest.mark.asyncio
async def test_async_ingestion_preserves_warmup_attempts_but_excludes_their_metrics(
    tmp_path: Path,
) -> None:
    database = ResultDatabase(tmp_path / "events.db")
    facts = PersistedFactIngestion(database, batch_size=20, flush_interval_s=60, queue_size=1)
    facts.begin_run("run", effective_config={}, run_facts=run_facts())
    facts.begin_trial(
        "trial", "run", workload_kind="session-request-rate", config={}, projection_policy={"steady": STEADY_POLICY}, trial_facts=trial_facts()
    )
    await facts.start()
    ticks = count(10, 10)
    publisher = EventPublisher(
        facts.ingest,
        id_factory=iter(f"event-{index}" for index in range(12)).__next__,
        monotonic_ns=lambda: next(ticks),
    )

    await publisher.publish("run", "trial", SessionStarted("session-1", "source-session"))
    await publisher.publish("run", "trial", SessionReady("session-1", "turn-1"))
    await publisher.publish("run", "trial", SessionRunning("session-1", "turn-1"))
    await publisher.publish("run", "trial", SessionThinking("session-1", 75))
    failed = _result("request-1", "attempt-1", RequestOutcome.CLIENT_ERROR)
    await publisher.publish(
        "run", "trial", RequestFailed("request-1", failed, logical_terminal=False)
    )
    await publisher.publish("run", "trial", RequestRetried("request-1", "attempt-1"))
    succeeded = _result("request-1", "attempt-2", RequestOutcome.SUCCESS)
    await publisher.publish("run", "trial", RequestCompleted("request-1", succeeded))
    await publisher.publish("run", "trial", PermitUnmet(45, "max_in_flight"))
    await publisher.publish("run", "trial", SessionCompleted("session-1", 1))
    await publisher.publish("run", "trial", SessionReplaced("session-2", "session-1"))
    await publisher.publish("run", "trial", SessionSupplyExhausted(1, 2, True))
    await publisher.publish(
        "run",
        "trial",
        RequestCompleted(
            "warmup-request",
            replace(
                succeeded,
                spec=replace(
                    succeeded.spec,
                    request_id="warmup-request",
                    attempt_id="warmup-attempt",
                ),
            ),
        ),
        phase=RunPhase.WARMUP,
    )
    await facts.flush()

    with database.connect() as connection:
        attempts = connection.execute(
            "SELECT attempt_id, request_id, phase, outcome, error_code "
            "FROM request_results ORDER BY attempt_id"
        ).fetchall()
        logical = connection.execute(
            "SELECT request_id, trial_id, phase, source_request_id, session_id, turn_id, "
            "outcome, terminal_attempt_id, attempt_count, retry_count FROM logical_requests "
            "ORDER BY phase, request_id"
        ).fetchall()
        permit = connection.execute(
            "SELECT event_id, trial_id, phase, kind, due_offset_ns, reason FROM arrival_facts"
        ).fetchone()
        session = connection.execute(
            "SELECT session_id, trial_id, source_unit_id, outcome, turns_started, "
            "turns_completed FROM session_results"
        ).fetchone()
        lifecycle = connection.execute(
        "SELECT session_id, kind, turn_id, detail_json FROM session_lifecycle_facts "
            "ORDER BY offset_ns, event_id"
        ).fetchall()

    assert attempts == [
        ("attempt-1", "request-1", "steady", "client_error", "server_error"),
        ("attempt-2", "request-1", "steady", "success", None),
        ("warmup-attempt", "warmup-request", "warmup", "success", None),
    ]
    assert lifecycle == [
        ("session-1", "active_admission", None, '{"expected_turns":null,"source_unit_id":"source-session"}'),
        ("session-1", "turn_dispatch_ready", "turn-1", "{}"),
        ("session-1", "running", "turn-1", "{}"),
        ("session-1", "waiting", None, '{"ready_at_ns":75}'),
        ("session-1", "completed", None, '{"turns_completed":1}'),
        ("session-2", "replacement", None, '{"replaced_session_id":"session-1"}'),
        (None, "supply_exhausted", None, '{"active_session_capacity":2,"capacity_shortfall":true,"trial_session_supply":1}'),
    ]
    assert logical == [
        (
            "request-1",
            "trial",
            "steady",
            "source-1",
            "session-1",
            "turn-1",
            "success",
            "attempt-2",
            2,
            1,
        ),
        (
            "warmup-request",
            "trial",
            "warmup",
            "source-1",
            "session-1",
            "turn-1",
            "success",
            "warmup-attempt",
            1,
            0,
        ),
    ]
    assert permit == ("event-7", "trial", "steady", "unmet_permit", 45, "max_in_flight")
    assert session == (
        "session-1",
        "trial",
        "source-session",
        "success",
        1,
        1,
    )
    assert facts.queue_high_water == 1

    await facts.close()
    await facts.start()
    await facts.close()


@pytest.mark.asyncio
async def test_close_rejects_late_ingest_without_dropping_accepted_batch(
    tmp_path: Path, monkeypatch
) -> None:
    database = ResultDatabase(tmp_path / "concurrent-close.db")
    facts = PersistedFactIngestion(database, batch_size=1, flush_interval_s=60, queue_size=2)
    facts.begin_run("run", effective_config={}, run_facts=run_facts())
    facts.begin_trial(
        "trial", "run", workload_kind="fixed-concurrency", config={}, projection_policy={"steady": STEADY_POLICY}, trial_facts=trial_facts()
    )
    write_started, allow_write = threading.Event(), threading.Event()
    write_batch = ingestion_module._write_batch

    def blocking_write_batch(database, batch) -> None:
        write_started.set()
        assert allow_write.wait(timeout=2)
        write_batch(database, batch)

    monkeypatch.setattr(ingestion_module, "_write_batch", blocking_write_batch)
    await facts.start()
    publisher = EventPublisher(facts.ingest)
    accepted = _result("accepted", "attempt-accepted", RequestOutcome.SUCCESS)
    await publisher.publish("run", "trial", RequestCompleted("accepted", accepted))
    assert await asyncio.to_thread(write_started.wait, 1)

    closing = asyncio.create_task(facts.close())
    await asyncio.sleep(0)
    await asyncio.sleep(0)
    late_result = replace(
        accepted,
        spec=replace(accepted.spec, request_id="late", attempt_id="attempt-late"),
    )
    late = asyncio.create_task(
        publisher.publish("run", "trial", RequestCompleted("late", late_result))
    )
    await asyncio.sleep(0)

    assert not late.done()
    allow_write.set()
    await closing
    with pytest.raises(RuntimeError, match="not started"):
        await late

    with database.connect() as connection:
        assert connection.execute("SELECT request_id FROM request_results").fetchall() == [
            ("accepted",)
        ]

    await facts.start()
    await facts.close()


@pytest.mark.asyncio
async def test_writer_failure_is_explicit_and_cleans_worker_and_transaction(
    tmp_path: Path,
) -> None:
    database = ResultDatabase(tmp_path / "writer-failure.db")
    facts = PersistedFactIngestion(database, batch_size=10, queue_size=1)
    facts.begin_run("run", effective_config={}, run_facts=run_facts())
    facts.begin_trial(
        "trial", "run", workload_kind="fixed-active-sessions", config={}, projection_policy={"steady": STEADY_POLICY}, trial_facts=trial_facts()
    )
    await facts.start()
    publisher = EventPublisher(facts.ingest, monotonic_ns=lambda: 10)

    completed = _result("request", "attempt", RequestOutcome.SUCCESS)
    await publisher.publish("run", "trial", RequestCompleted("request", completed))
    await publisher.publish("run", "trial", SessionCompleted("missing-session", 0))

    with pytest.raises(ResultPersistenceError, match="terminal event has no start"):
        await facts.flush()
    with pytest.raises(ResultPersistenceError, match="terminal event has no start"):
        await facts.close()

    with database.connect() as connection:
        assert connection.execute("SELECT COUNT(*) FROM session_results").fetchone() == (0,)
        assert connection.execute("SELECT COUNT(*) FROM request_results").fetchone() == (0,)
        assert connection.execute("SELECT COUNT(*) FROM logical_requests").fetchone() == (0,)
        assert connection.execute("SELECT COUNT(*) FROM metric_samples").fetchone() == (0,)


@pytest.mark.asyncio
async def test_cancelled_close_commits_accepted_batch_and_leaves_no_worker(
    tmp_path: Path,
) -> None:
    database = ResultDatabase(tmp_path / "cancel-close.db")
    facts = PersistedFactIngestion(database, batch_size=100, flush_interval_s=60, queue_size=2)
    facts.begin_run("run", effective_config={}, run_facts=run_facts())
    facts.begin_trial(
        "trial", "run", workload_kind="fixed-concurrency", config={}, projection_policy={"steady": STEADY_POLICY}, trial_facts=trial_facts()
    )
    await facts.start()
    publisher = EventPublisher(facts.ingest)
    for index in range(12):
        result = _result(f"request-{index}", f"attempt-{index}", RequestOutcome.SUCCESS)
        result = replace(
            result,
            spec=replace(
                result.spec,
                request_id=f"request-{index}",
                attempt_id=f"attempt-{index}",
            ),
        )
        await publisher.publish("run", "trial", RequestCompleted(result.spec.request_id, result))

    closing = asyncio.create_task(facts.close())
    await asyncio.sleep(0)
    closing.cancel()
    with pytest.raises(asyncio.CancelledError):
        await closing

    assert 0 < facts.queue_high_water <= 2
    with database.connect() as connection:
        assert connection.execute("SELECT COUNT(*) FROM request_results").fetchone() == (12,)
        assert connection.execute("SELECT COUNT(*) FROM logical_requests").fetchone() == (12,)

    await facts.start()
    reopened = _result("reopened", "attempt-reopened", RequestOutcome.SUCCESS)
    await publisher.publish("run", "trial", RequestCompleted("reopened", reopened))
    await facts.close()

    with database.connect() as connection:
        assert connection.execute("SELECT COUNT(*) FROM request_results").fetchone() == (13,)
