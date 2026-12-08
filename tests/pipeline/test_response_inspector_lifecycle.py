import asyncio
from contextlib import AsyncExitStack
from types import SimpleNamespace

import pytest

from perf_benchmark.pipeline.resources import own
from perf_benchmark.pipeline.results.inspection import InspectionRun, inspection_bindings
from perf_benchmark.runtime.cancellation import CancellationToken


class Body:
    body_store_enabled = True
    endpoint = "private"
    settings = {"memory_bytes": 128, "queue_records": 1, "queue_bytes": 64, "max_body_bytes": 64}

    def __init__(self):
        self.waiting = 1
        self.events = []
        self.rows = []
        self.poll_started = asyncio.Event()

    async def open_body_store(self, run_id, base_dir):
        self.events.append("open_store")
        return self

    async def verdicts(self, limit):
        self.poll_started.set()
        return self.rows

    async def stop_intake(self):
        self.events.append("stop_intake")

    async def pending(self):
        return self.waiting

    async def diagnostics(self):
        return {"pending": self.waiting}

    async def acknowledge(self, ids):
        self.events.append(("ack", ids))
        self.rows.clear()
        self.waiting = 0

    async def close(self):
        self.events.append("close_store")


class Inspector:
    drain_timeout_seconds = 0.02

    def __init__(self, body):
        self.events = body.events
        self.dead = False

    def inspection_config(self):
        return {"confidence": 0.8, "modelid": "test-judge"}

    async def start_inspection(self, endpoint):
        assert endpoint == Body.endpoint
        self.events.append("start_judge")
        return self

    def check_health(self):
        if self.dead:
            raise RuntimeError("worker already exited")

    async def close(self):
        self.events.append("close_judge")
        if self.dead:
            raise RuntimeError("worker exited")


class Sink:
    def __init__(self):
        self.measurements = {}
        self.live = []

    async def write_run_measurement(self, name, value):
        self.measurements[name] = value

    async def try_write_inspection_state(self, state):
        self.live.append(state)

    async def commit_inspections(self, run_id, rows):
        return [r["id"] for r in rows]


def binding(saver, *exporters):
    return {"saver": SimpleNamespace(plugin=saver),
            "exporter": SimpleNamespace(plugin=exporters)}


async def test_disabled_inspection_and_saver_only_lifecycle(tmp_path):
    body = Body()
    inspector = Inspector(body)
    body.body_store_enabled = False
    assert inspection_bindings(binding(body, object())) == (None, None)
    with pytest.raises(ValueError, match="body_store"):
        inspection_bindings(binding(body, inspector))
    body.body_store_enabled = True
    store, plugin = inspection_bindings(binding(body, object()))
    assert store is body and plugin is None
    sink = Sink()
    run = InspectionRun("r", sink)
    await run.start(store, plugin, tmp_path)
    await run.close()
    assert body.events == ["open_store", "stop_intake", "close_store"]
    assert sink.measurements["response_inspector_state"]["coverage"] == {"pending": 1}
    assert "response_inspector" not in sink.measurements


async def test_worker_death_records_coverage_and_closes_store(tmp_path):
    body, sink = Body(), Sink()
    inspector = Inspector(body)
    inspector.dead = True
    run = InspectionRun("r", sink)
    await run.start(body, inspector, tmp_path)
    await asyncio.wait_for(run.pump, 1)
    await run.close()
    assert any(snapshot["status"] == "sidecar_failed" for snapshot in sink.live)
    assert sink.measurements["response_inspector_state"] == {
        "status": "sidecar_failed", "coverage": {"pending": 1},
    }
    assert body.events == ["open_store", "start_judge", "stop_intake", "close_judge", "close_store"]


async def test_drain_deadline_stops_an_inflight_sidecar_poll_and_retains_pending(tmp_path):
    body, sink = Body(), Sink()
    never_returns = asyncio.Event()

    async def stalled_poll(limit):
        body.poll_started.set()
        await never_returns.wait()
        return []

    body.verdicts = stalled_poll
    run = InspectionRun("r", sink)
    await run.start(body, Inspector(body), tmp_path)
    try:
        await asyncio.wait_for(body.poll_started.wait(), 1)
        await asyncio.wait_for(run.close(), 0.5)
    finally:
        never_returns.set()
    assert sink.measurements["response_inspector_state"] == {
        "status": "drain_timeout", "coverage": {"pending": 1},
    }
    assert body.events[-3:] == ["stop_intake", "close_judge", "close_store"]


async def test_cancelling_owner_waits_for_cleanup_and_partial_coverage(tmp_path):
    body, sink = Body(), Sink()
    run = InspectionRun("r", sink)
    started = asyncio.Event()
    wait_forever = asyncio.Event()

    async def owner():
        async with AsyncExitStack() as resources:
            own(resources, run.close)
            await run.start(body, Inspector(body), tmp_path)
            started.set()
            await wait_forever.wait()

    task = asyncio.create_task(owner())
    await asyncio.wait_for(started.wait(), 1)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await asyncio.wait_for(task, 1)
    assert sink.measurements["response_inspector_state"] == {
        "status": "drain_timeout", "coverage": {"pending": 1},
    }
    assert body.events == ["open_store", "start_judge", "stop_intake", "close_judge", "close_store"]


async def test_official_writer_failure_propagates_without_acknowledging(tmp_path):
    body, sink = Body(), Sink()
    body.rows = [{"id": "sample"}]

    async def broken_writer(run_id, rows):
        raise OSError("formal writer failed")

    sink.commit_inspections = broken_writer
    run = InspectionRun("r", sink)
    await run.start(body, Inspector(body), tmp_path)
    with pytest.raises(OSError, match="formal writer failed"):
        await asyncio.wait_for(run.close(), 1)
    assert body.rows == [{"id": "sample"}]
    assert body.events == ["open_store", "start_judge", "stop_intake", "close_judge", "close_store"]


async def test_worker_startup_failure_releases_already_owned_store(tmp_path):
    body, sink = Body(), Sink()
    inspector = Inspector(body)

    async def failed_start(endpoint):
        raise RuntimeError("startup failed")

    inspector.start_inspection = failed_start
    run = InspectionRun("r", sink)
    with pytest.raises(RuntimeError, match="startup failed"):
        async with AsyncExitStack() as resources:
            own(resources, run.close)
            await run.start(body, inspector, tmp_path)
    assert body.events == ["open_store", "stop_intake", "close_store"]
    assert sink.measurements["response_inspector_state"]["status"] in {"sidecar_failed", "startup_failed"}


async def test_capture_bounds_include_inflight_and_releases_handles_off_loop(tmp_path):
    import threading
    import json

    body, sink = Body(), Sink()
    body.waiting = 0
    started, unblock = asyncio.Event(), asyncio.Event()
    main = threading.get_ident()

    class Answer:
        byte_count = 3
        released = 0
        data = b"abc"

        def read_chunk(self, size):
            assert threading.get_ident() != main and size <= 65536
            chunk, self.data = self.data, b""
            return chunk

        def release(self):
            self.released += 1

    async def save(payload):
        assert json.loads(payload)["text"] == "abc"
        started.set()
        await unblock.wait()
        return "saved"

    body.save = save
    run = InspectionRun("r", sink)
    await run.start(body, Inspector(body), tmp_path)
    first, second = Answer(), Answer()
    try:
        assert run.capture.offer("t", "s", "a", 1, handle=first, complete=True, reason=None) is None
        await asyncio.wait_for(started.wait(), 1)
        assert run.capture.offer("t", "s", "b", 1, handle=second, complete=True, reason=None) == "queue_full"
    finally:
        unblock.set()
        await run.close()
    assert first.released == second.released == 1
    assert sink.measurements["response_inspector_state"]["coverage"]["queue_full"] == 1


async def test_transient_ack_failure_still_commits_subsequent_verdicts(tmp_path):
    body, sink = Body(), Sink()
    body.rows = [{"id": "first"}]
    inspector = Inspector(body)
    inspector.drain_timeout_seconds = 2.0
    failures = 0
    second_ack = asyncio.Event()
    original_ack = body.acknowledge

    async def flaky_ack(ids):
        nonlocal failures
        if failures == 0:
            failures += 1
            raise OSError("temporary IPC failure")
        await original_ack(ids)
        if ids == ["first"]:
            body.rows, body.waiting = [{"id": "second"}], 1
        else:
            second_ack.set()

    body.acknowledge = flaky_ack
    run = InspectionRun("r", sink)
    await run.start(body, inspector, tmp_path)
    try:
        await asyncio.wait_for(second_ack.wait(), 1.5)
    finally:
        await run.close()
    assert [event for event in body.events if isinstance(event, tuple)] == [
        ("ack", ["first"]), ("ack", ["second"]),
    ]
    assert sink.measurements["response_inspector_state"]["status"] == "finished"


async def test_ipc_retries_once_after_read_failure_and_bounds_failed_ack(tmp_path):
    body, sink = Body(), Sink()
    body.rows = [{"id": "sample"}]
    reads = acks = 0

    async def read(limit):
        nonlocal reads
        reads += 1
        if reads == 1:
            raise OSError("temporary read error")
        return body.rows

    async def ack(ids):
        nonlocal acks
        acks += 1
        raise OSError("persistent acknowledgement error")

    body.verdicts, body.acknowledge = read, ack
    run = InspectionRun("r", sink)
    await run.start(body, Inspector(body), tmp_path)
    try:
        await asyncio.wait_for(run.pump, 2)
    finally:
        await run.close()
    assert reads == 2 and acks == 3
    assert body.rows == [{"id": "sample"}]
    assert sink.measurements["response_inspector_state"]["status"] == "acknowledgement_failed"


async def test_stop_during_drain_interrupts_a_stalled_poll(tmp_path):
    body, sink = Body(), Sink()
    started = asyncio.Event()

    async def pending():
        started.set()
        await asyncio.Event().wait()

    body.pending = pending
    token = CancellationToken()
    inspector = Inspector(body)
    inspector.drain_timeout_seconds = 30
    run = InspectionRun("r", sink)
    await run.start(body, inspector, tmp_path)
    closing = asyncio.create_task(run.close(cancellation=token))
    await asyncio.wait_for(started.wait(), 1)
    token.cancel("workbench stopped the job")
    await asyncio.wait_for(closing, 1)
    assert sink.measurements["response_inspector_state"] == {
        "status": "interrupted", "coverage": {"pending": 1},
    }


async def test_cancellation_during_stalled_save_bounds_shutdown_and_releases_queued_body(tmp_path):
    body, sink = Body(), Sink()
    body.settings = {**body.settings, "queue_records": 2}
    started = asyncio.Event()
    token = CancellationToken()

    class Empty:
        byte_count = 0
        released = 0

        def read_chunk(self, size):
            return b""

        def release(self):
            self.released += 1

    async def save(payload):
        started.set()
        await asyncio.Event().wait()

    body.save = save
    run = InspectionRun("r", sink)
    await run.start(body, Inspector(body), tmp_path)
    answers = [Empty(), Empty()]
    for i, answer in enumerate(answers):
        run.capture.offer("t", "s", str(i), 1, handle=answer, complete=True, reason=None)
    await asyncio.wait_for(started.wait(), 1)
    closing = asyncio.create_task(run.close(cancellation=token))
    await asyncio.sleep(0)
    token.cancel("workbench stopped the job")
    await asyncio.wait_for(closing, 2)
    assert all(a.released == 1 for a in answers)
    assert run.capture.sender.done()
    state = sink.measurements["response_inspector_state"]
    assert state["status"] == "interrupted"
    assert state["coverage"]["send_interrupted"] == 2
