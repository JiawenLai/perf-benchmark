from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

import pytest

from perf_benchmark.core.events import EventEnvelope, RunPhase, SessionStarted
from perf_benchmark.results.ingestion import (
    FactIngestionBackpressure,
    PersistedFactIngestion,
    _append_wal,
)
from perf_benchmark.results.schema import ResultDatabase

from result_facts_support import STEADY_POLICY, run_facts, trial_facts


def _event(event_id: str, sequence: int = 0) -> EventEnvelope:
    return EventEnvelope(
        event_id,
        sequence,
        1,
        "run",
        "trial",
        RunPhase.STEADY,
        datetime.now(timezone.utc),
        sequence,
        SessionStarted("session-1", "unit-1"),
    )


@pytest.mark.asyncio
async def test_pending_wal_is_replayed_after_ingestion_restart(tmp_path: Path) -> None:
    database = ResultDatabase(tmp_path / "facts.db")
    facts = PersistedFactIngestion(database, queue_size=2, batch_size=2)
    facts.begin_run("run", effective_config={}, run_facts=run_facts())
    facts.begin_trial(
        "trial",
        "run",
        workload_kind="fixed-concurrency",
        config={},
        projection_policy={"steady": STEADY_POLICY},
        trial_facts=trial_facts(),
    )
    event = _event("event-1")
    assert _append_wal(database, event, 4)

    restarted = PersistedFactIngestion(database, queue_size=2, batch_size=2)
    await restarted.start()
    await restarted.close()

    with database.connect() as connection:
        assert connection.execute(
            "SELECT session_id, source_unit_id FROM session_results"
        ).fetchall() == [("session-1", "unit-1")]
        assert connection.execute("SELECT COUNT(*) FROM fact_wal").fetchone() == (0,)

    await restarted.start()
    await restarted.ingest(event)
    await restarted.flush()
    with database.connect() as connection:
        assert connection.execute("SELECT COUNT(*) FROM session_results").fetchone() == (1,)
    await restarted.close()


def test_wal_has_a_hard_pending_bound(tmp_path: Path) -> None:
    database = ResultDatabase(tmp_path / "bounded.db")
    assert _append_wal(database, _event("event-1", 1), 2)
    assert _append_wal(database, _event("event-2", 2), 2)
    with pytest.raises(FactIngestionBackpressure, match="capacity 2"):
        _append_wal(database, _event("event-3", 3), 2)


def test_duplicate_event_id_is_accepted_once(tmp_path: Path) -> None:
    database = ResultDatabase(tmp_path / "dedup.db")
    event = _event("stable-event")
    assert _append_wal(database, event, 2)
    assert not _append_wal(database, event, 2)
    with database.connect() as connection:
        assert connection.execute("SELECT COUNT(*) FROM fact_event_ids").fetchone() == (1,)
        assert connection.execute("SELECT COUNT(*) FROM fact_wal").fetchone() == (1,)
