"""Reliability gates for the opt-in benchmark result-process experiment."""
import asyncio
from contextlib import suppress
from dataclasses import replace
import json
import os
from pathlib import Path
import pickle
import sys
from threading import get_ident
from time import sleep, monotonic
from types import MappingProxyType, SimpleNamespace
from typing import cast

import pytest

sys.path.insert(0, str(Path(__file__).parents[2]))

from benchmarks.result_process import ResultProcess, ResultProcessError, _encode
from perf_benchmark.core.models import (
    LifecycleMeasurements, RequestMeasurements, Run, Session, SessionMeasurements,
    Trial, Turn, TurnMeasurements,
)
from perf_benchmark.pipeline.async_writer import BatchWriterOverloaded
from perf_benchmark.pipeline.context import MetricsContext, SaverContext
from perf_benchmark.pipeline.contracts.executor import AttemptResult
from perf_benchmark.pipeline.contracts.saver import SaverArtifact, SaverPlugin
from perf_benchmark.pipeline.contracts.metrics import MetricsPlugin
from perf_benchmark.pipeline.payloads import PayloadRef
from perf_benchmark.plugins import create_registry
from perf_benchmark.runtime.cancellation import CancellationToken


class AuditSaver:
    def __init__(self, settings):
        self.path = Path(settings["path"])
        self.failure = settings.get("failure")
        self.artifact = SaverArtifact("audit", str(self.path))

    def create_backend(self, run, ctx):
        return self

    def log(self, operation, **kwargs):
        with self.path.open("a") as stream:
            stream.write(json.dumps(dict(operation=operation, pid=os.getpid(),
                                         thread=get_ident(), **kwargs)) + "\n")

    def open(self):
        self.log("open")
        if self.failure == "open":
            raise RuntimeError("injected open failure")

    def write_batch(self, records):
        if self.failure == "blocked":
            deadline = monotonic() + 10
            while not self.path.with_suffix(".release").exists():
                if monotonic() > deadline:
                    raise TimeoutError("test did not release writer")
                sleep(.01)
        if self.failure == "write":
            raise RuntimeError("injected write failure")
        for record in records:
            self.log("record", kind=type(record).__name__, id=getattr(record, "id", None),
                     metadata=dict(getattr(record, "metadata", {})))

    def finalize(self, record):
        self.log("finalize")

    def open_reader(self, location):
        return location

    def close(self):
        self.log("close")


def setup(root, *, audit=None):
    registry = create_registry()
    metrics = registry.bind("metrics", "standard", {})
    saver = registry.bind("saver", "sqlite", {"path": str(root / "results.db")})
    if audit is not None:
        saver = replace(saver, spec=replace(saver.spec, factory=AuditSaver), settings=audit,
                        plugin=AuditSaver(audit))
    cancellation = CancellationToken()
    ctx = SimpleNamespace(base_dir=root, cancellation=cancellation,
                          metrics_context=lambda: MetricsContext(cancellation),
                          saver_context=lambda: SaverContext(root, cancellation))
    run = Run(id="run", name="test")
    return metrics, saver, run, ctx


async def start(root, *, audit=None):
    return await ResultProcess.create(*setup(root, audit=audit))


def test_wire_preserves_nested_frozen_facts():
    value = MappingProxyType({"nested": MappingProxyType({"items": (1, 2)})})
    decoded = pickle.loads(_encode(value))
    assert decoded == value
    with pytest.raises(TypeError):
        decoded["nested"]["new"] = True


async def test_same_child_and_single_saver_thread_with_immutable_input(tmp_path):
    path = tmp_path / "audit.jsonl"
    service = await start(tmp_path, audit={"path": str(path)})
    try:
        session = Session(id="session", trial_id="trial", turns=[], metadata={"labels": ["original"]})
        await service.saver.write_session(session)
        labels = session.metadata["labels"]
        assert isinstance(labels, list)
        labels.append("mutated")
        await service.saver.flush()
        lines = [json.loads(line) for line in path.read_text().splitlines()]
        assert lines[-1]["metadata"] == {"labels": ["original"]}
        assert service.budgets["saver"].count() == 0
    finally:
        await service.metrics.close()
        await service.close()
    lines = [json.loads(line) for line in path.read_text().splitlines()]
    assert {line["pid"] for line in lines} == {service.process.pid}
    assert service.process.pid != os.getpid()
    assert len({line["thread"] for line in lines}) == 1
    assert [line["operation"] for line in lines].count("close") == 1
    assert service.process.exitcode == 0


async def test_metrics_flush_transfers_and_saver_flush_commits_all_attempts(tmp_path):
    import sqlite3

    service = await start(tmp_path)
    try:
        await populate(service.metrics, service.saver)
        await service.metrics.writer.flush()
        assert service.budgets["metrics"].count() == 0
        await service.saver.flush()
        assert service.budgets["saver"].count() == 0
        def counts():
            with sqlite3.connect(tmp_path / "results.db") as db:
                return [db.execute(f"SELECT count(*) FROM {name}").fetchone()[0]
                        for name in ("attempts", "turns", "sessions")]
        assert await asyncio.to_thread(counts) == [2, 1, 1]
    finally:
        await service.metrics.close()
        await service.close()


@pytest.mark.parametrize("stage", ["metrics", "saver"])
async def test_overload_is_atomic_cancels_and_keeps_prior_commit(tmp_path, stage):
    path = tmp_path / "audit.jsonl"
    service = await start(tmp_path, audit={"path": str(path)})
    await service.saver.write_session(Session(id="committed", trial_id="trial", turns=[]))
    await service.saver.flush()
    try:
        with pytest.raises(BatchWriterOverloaded):
            getattr(service, stage).writer.submit_many((None,) * 8193)
        await asyncio.wait_for(service.cancellation.wait(), 2)
        assert service.budgets[stage].count() == 0
        assert '"id": "committed"' in path.read_text()
    finally:
        with suppress(ResultProcessError):
            await asyncio.wait_for(service.close(), 5)
    assert not service.process.is_alive()


async def test_child_death_rejects_pending_work_and_cleans_up(tmp_path):
    service = await start(tmp_path)
    service.process.kill()
    await asyncio.wait_for(service.cancellation.wait(), 3)
    with pytest.raises(ResultProcessError):
        await asyncio.wait_for(service.saver.flush(), 3)
    with pytest.raises(ResultProcessError):
        await asyncio.wait_for(service.close(), 5)
    assert not service.process.is_alive()
    assert service.reader is not None
    assert not service.reader.is_alive()


async def test_writer_failure_is_reported_without_future_submission(tmp_path):
    service = await start(tmp_path, audit={"path": str(tmp_path / "audit"), "failure": "write"})
    await service.saver.write_session(Session(id="fail", trial_id="trial", turns=[]))
    await asyncio.wait_for(service.cancellation.wait(), 3)
    assert service.error is not None
    assert service.error.stage == "saver"
    with pytest.raises(ResultProcessError, match="write failure"):
        await service.saver.flush()
    with suppress(ResultProcessError):
        await asyncio.wait_for(service.close(), 5)
    assert not service.process.is_alive()


async def test_startup_failure_is_reported(tmp_path):
    with pytest.raises(ResultProcessError, match="open failure"):
        await asyncio.wait_for(start(tmp_path, audit={"path": str(tmp_path / "audit"),
                                                    "failure": "open"}), 10)


class Unencodable:
    def __reduce__(self):
        raise ValueError("injected encoding failure")


async def test_encoding_failure_cancels_and_rejects_flush(tmp_path):
    service = await start(tmp_path)
    try:
        service.metrics.writer.submit(Unencodable())
        await asyncio.wait_for(service.cancellation.wait(), 3)
        assert service.metrics.writer.error.stage == "process"
        with pytest.raises(ValueError, match="encoding failure"):
            await asyncio.wait_for(service.metrics.writer.flush(), 3)
    finally:
        with suppress(ValueError, ResultProcessError):
            await asyncio.wait_for(service.close(), 5)
    assert not service.process.is_alive()


async def test_saver_budget_includes_received_and_in_flight_records(tmp_path):
    path = tmp_path / "audit.jsonl"
    service = await start(tmp_path, audit={"path": str(path), "failure": "blocked"})
    try:
        for index in range(8192):
            await service.saver.write_session(Session(id=str(index), trial_id="trial", turns=[]))
        # Transport ACK means receipt only: it must not free uncommitted credits.
        await asyncio.wait_for(service.writer.flush(), 5)
        assert service.budgets["saver"].count() == 8192
        with pytest.raises(BatchWriterOverloaded):
            await service.saver.write_session(Session(id="overflow", trial_id="trial", turns=[]))
    finally:
        path.with_suffix(".release").touch()
        with suppress(ResultProcessError):
            await asyncio.wait_for(service.close(), 5)
    assert '"id": "overflow"' not in path.read_text()
    assert service.budgets["saver"].count() == 0


async def populate(metrics, saver):
    trial = Trial(id="trial", run_id="run")
    await saver.write_trial(trial)
    session = Session(id="session", trial_id="trial", turns=[],
                      measurements=SessionMeasurements(LifecycleMeasurements(1, 40)))
    await saver.write_session(session)
    collector = await metrics.open_trial(trial)
    turn = Turn(id="turn", session_id="session", status="succeeded",
                request_payload_ref=PayloadRef(0, 0),
                measurements=TurnMeasurements(LifecycleMeasurements(1, 40),
                    RequestMeasurements(attempts=2, started_ns=20, response_completed_ns=30,
                                        response_mode="non_stream"), 1))
    for attempt in (1, 2):
        result = AttemptResult(turn.id, attempt,
            status="failed" if attempt == 1 else "succeeded",
            request=RequestMeasurements(attempts=attempt, started_ns=attempt * 10,
                response_completed_ns=attempt * 10 + 5, response_mode="non_stream"))
        collector.record_attempt(turn, result)
    collector.record_turn(turn)
    session.turns.append(turn)
    collector.record_session(session)
    await metrics.writer.flush()
    await saver.flush()
    await collector.close()


async def test_sqlite_measurements_and_metrics_match_thread_hosts(tmp_path):
    import sqlite3
    from perf_benchmark.pipeline.metrics import MetricsRuntime
    from perf_benchmark.pipeline.saver import SaverRuntime

    service = await start(tmp_path)
    direct_root = tmp_path / "direct"
    direct_root.mkdir()
    m, s, run, ctx = setup(direct_root)
    sink = await SaverRuntime.create(cast(SaverPlugin, s.plugin), run, ctx.saver_context())
    metrics = await MetricsRuntime.create(cast(MetricsPlugin, m.plugin), ctx.metrics_context(),
                                          publish_results=sink.write_results)
    try:
        await populate(service.metrics, service.saver)
        await populate(metrics, sink)
        def snapshot(path):
            with sqlite3.connect(path) as db:
                names = [row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")]
                # Database identity, Run creation timestamp, and commit sequence are per database.
                return {name: sorted(db.execute(f'SELECT * FROM "{name}"').fetchall(), key=repr)
                        for name in names if name not in {"runs", "result_identity", "result_changes", "sqlite_sequence"}}
        remote_rows = await asyncio.to_thread(snapshot, tmp_path / "results.db")
        direct_rows = await asyncio.to_thread(snapshot, direct_root / "results.db")
        assert remote_rows == direct_rows
    finally:
        await metrics.close()
        await sink.close()
        await service.metrics.close()
        await service.close()


@pytest.mark.parametrize("fault", ["http", "disconnect", "stream", "cancel", "metrics-overload", "saver-overload"])
def test_http_pipeline_faults_preserve_commits_and_exit(fault):
    import subprocess

    completed = subprocess.run([
        sys.executable, str(Path(__file__).parents[2] / "benchmarks/client_saturation.py"),
        "--scenario", "full", "--result-process", "--concurrency", "1" if fault == "http" else "4", "--warmup", ".05",
        "--duration", ".4" if fault == "http" else "1", "--chunks", "4", "--rate", "20", "--repetitions", "1",
        "--fault", fault, "--json",
    ], capture_output=True, text=True, timeout=30)
    assert completed.returncode == 1, (completed.stdout, completed.stderr)
    result = json.loads(completed.stdout)
    assert result["transport_outcomes"]["unresolved"] == 0
    assert result["result_process"]["exit_code"] == 0
    assert result["committed_turns_after_run"] > 0
    assert not result["cleanup"]["http_open"]
    assert not result["cleanup"]["decoder_open"]
    if fault in {"http", "disconnect", "stream"}:
        assert result["failed"] > 0
        assert result["fatal"] is None
        assert result["cleanup"]["errors"] == []
    elif fault == "cancel":
        assert result["cancelled"] > 0
        assert result["cleanup"]["errors"] == []
    else:
        assert "record budget is full" in result["fatal"]
        assert any(result["writer_errors"].values())
