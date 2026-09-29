"""Diagnostic mailbox correctness; these do not certify a production backend."""
import asyncio

import pytest

from benchmarks.process_results import Owner
from perf_benchmark.runtime.cancellation import CancellationToken


async def test_receipts_only_wake_admission_with_real_headroom():
    owner = Owner(CancellationToken(), 100, 0, 0, "multi-values")
    port = owner.ports[0]
    port.unfinished_tasks = 2200
    owner.pending[1] = []
    owner.receipt(('consumed', 1, (100, 0), [], (1, 36, 0)))
    assert port.unfinished_tasks == 2100
    assert not port.ready.is_set()
    owner.pending[2] = []
    owner.receipt(('consumed', 2, (100, 0), [], (2, 72, 0)))
    assert port.unfinished_tasks == 2000
    assert port.ready.is_set()
    await port.wait_for_headroom()


async def test_failure_resolves_control_even_before_sender_takes_it():
    owner = Owner(CancellationToken(), 100, 0, 0, "multi-values")
    owner.started.set_result(None)
    call = asyncio.create_task(owner.call(0, 'barrier', ()))
    await asyncio.sleep(0)
    assert owner.calls and not owner.pending
    owner.fail('child disconnected')
    with pytest.raises(RuntimeError, match='child disconnected'):
        await asyncio.wait_for(call, 1)
    assert not owner.calls
    assert all(port.ready.is_set() for port in owner.ports)


def test_sample_ipc_uses_native_buffer_and_restores_native_ownership():
    from io import BytesIO
    import pickle
    import struct
    from perf_benchmark import _native
    from benchmarks.process_results import Encoder
    raw = struct.pack('=6q', 1, 50_000_000, 8, 2, 100_000_000, 8)
    samples = _native.OutputSamples(raw)
    buffer = BytesIO()
    Encoder(buffer, protocol=5).dump(samples)
    restored = pickle.loads(buffer.getvalue())
    del samples
    assert isinstance(restored, _native.OutputSamples)
    assert bytes(restored) == raw
    assert restored[1] == (2, 100_000_000, 8)
    assert memoryview(restored).readonly


async def test_interleaved_session_starts_preserve_all_facts_and_commit_receipts(tmp_path):
    from benchmarks.result_pipeline import events, read_counts
    from perf_benchmark.core.models import Run, Session, Trial
    from perf_benchmark.pipeline.contracts.results import SessionResultRecord
    from perf_benchmark.pipeline.results.saver import _snapshot, _trial_records
    from perf_benchmark.plugins.metrics.standard import StandardMetrics
    from perf_benchmark.plugins.saver.sqlite import SQLiteSaver

    path = tmp_path / 'results.db'
    run, trial = Run(id='run', name='process-probe'), Trial(id='trial')
    run.register_trial(trial)
    owner = Owner(CancellationToken(), 100, 0, 0, 'multi-values')
    await owner.start(StandardMetrics({}), SQLiteSaver({'path': str(path)}), run, tmp_path, 1)
    try:
        owner.ports[1].submit_many(tuple(_trial_records(trial, None)))
        for event in events(1100):
            if isinstance(event, Session):
                owner.ports[1].submit(_snapshot(SessionResultRecord, event, turn_count=1))
            else:
                owner.ports[0].submit(event)
            for port in owner.ports:
                await port.wait_for_headroom()
        await owner.ports[0].flush()
        assert read_counts(path) == {'turns': 1100, 'attempts': 1100, 'sessions': 1100}
        assert all(port.qsize() == 0 for port in owner.ports)
        assert owner.produced_records == owner.committed_records > 0
    finally:
        await owner.close()
    stats = owner.stats['consumer']
    assert stats['facts'] == 1100 * 11
    assert stats['metric_batches'] <= stats['frames']


def test_output_batches_span_input_frames_and_flush_at_deadline(monkeypatch):
    from benchmarks.process_results import OutputBatch
    now = [10.0]
    monkeypatch.setattr('benchmarks.process_results.perf_counter', lambda: now[0])
    writes = []
    from concurrent.futures import Future
    def write(rows):
        writes.append(rows)
        future = Future()
        future.set_result(None)
        return future
    output = OutputBatch(write, 100)
    output.append(tuple(range(36)))
    output.append(tuple(range(36, 72)))
    assert not writes and output.produced == 72 and output.committed == 0
    now[0] = 10.05
    assert output.remaining_wait() == pytest.approx(.05)
    output.append(tuple(range(72, 108)))
    assert writes == [tuple(range(100))]
    assert output.committed == 100 and output.produced == 108
    now[0] = 10.15
    assert output.remaining_wait() == 0
    output.flush()
    assert writes[-1] == tuple(range(100, 108))
    assert output.committed == output.produced == 108 and not output.pending


def test_failed_commit_does_not_advance_watermark_or_drop_pending():
    from benchmarks.process_results import OutputBatch
    def fail(rows):
        from concurrent.futures import Future
        future = Future()
        future.set_exception(OSError('disk full'))
        return future
    output = OutputBatch(fail, 100)
    output.append((1, 2, 3))
    with pytest.raises(OSError, match='disk full'):
        output.flush()
    assert output.committed == 0 and output.produced == 3
    assert output.active_records == (1, 2, 3)


async def test_consumption_releases_input_without_claiming_commit():
    owner = Owner(CancellationToken(), 100, 0, 0, 'multi-values')
    owner.ports[0].unfinished_tasks = 100
    owner.pending[1] = []
    owner.receipt(('consumed', 1, (100, 0), [], (1, 36, 0)))
    assert owner.ports[0].qsize() == 0
    assert owner.ports[1].qsize() == 36
    assert owner.committed_records == 0
    owner.receipt(('committed', (1, 36, 36)))
    assert owner.ports[1].qsize() == 0 and owner.committed_records == 36


@pytest.mark.parametrize('receipt', [
    ('consumed', 2, (1, 0), [], (2, 0, 0)),
    ('consumed', 1, (2, 0), [], (1, 0, 0)),
    ('consumed', 1, (1, 0), [None], (1, 0, 0)),
    ('consumed', 1, (1, 0), [], (1, 201, 0)),
    ('committed', (1, 0, 0)),
])
async def test_invalid_receipts_fail_without_releasing_credits(receipt):
    owner = Owner(CancellationToken(), 100, 0, 0, 'multi-values')
    owner.started.set_result(None)
    owner.ports[0].unfinished_tasks = 1
    owner.pending[1] = []
    owner.receipt(receipt)
    assert owner.error is not None
    assert owner.ports[0].unfinished_tasks == 1
    assert owner.consumed_sequence == owner.produced_records == owner.committed_records == 0


async def test_custom_capacity_keeps_output_reservation_and_notifies_waiters():
    owner = Owner(CancellationToken(), 100, 0, 0, 'multi-values')
    port = owner.ports[1]
    port.configure(500, 200)
    port.submit_many(tuple(range(300)))
    waiting = asyncio.create_task(port.wait_for_headroom())
    await asyncio.sleep(0)
    assert not waiting.done()
    owner.pending[1] = []
    owner.receipt(('consumed', 1, (0, 150), [], (1, 150, 150)))
    await asyncio.wait_for(waiting, 1)
    assert port.snapshot()['written'] == 150
    assert port.wait_calls == 1
    with pytest.raises(ValueError):
        port.configure(500, 200)
    port.submit_many(tuple(range(150)))
    from perf_benchmark.pipeline.results.async_writer import BatchWriterOverloaded
    with pytest.raises(BatchWriterOverloaded, match='capacity exceeded'):
        port.submit(1)
    # Consume the startup future failure used by this unstarted owner.
    assert owner.started.exception() is not None


async def test_child_idle_tail_commits_without_new_input_and_death_fails_waiter(tmp_path):
    from benchmarks.result_pipeline import read_counts
    from perf_benchmark.core.models import Run, Session, Trial
    from perf_benchmark.pipeline.contracts.results import SessionResultRecord
    from perf_benchmark.pipeline.results.saver import _snapshot, _trial_records
    from perf_benchmark.plugins.metrics.standard import StandardMetrics
    from perf_benchmark.plugins.saver.sqlite import SQLiteSaver

    run, trial = Run(id='run', name='idle'), Trial(id='trial')
    run.register_trial(trial)
    owner = Owner(CancellationToken(), 100, 0, 0, 'multi-values')
    path = tmp_path / 'idle.db'
    await owner.start(StandardMetrics({}), SQLiteSaver({'path': str(path)}), run, tmp_path, 1)
    try:
        owner.ports[1].submit_many(tuple(_trial_records(trial, None)))
        await owner.ports[1].flush()
        before = owner.committed_records
        idle_commit = asyncio.get_running_loop().create_future()
        states = []
        receipt = owner.receipt
        def observe(value):
            receipt(value)
            states.append((owner.produced_records, owner.committed_records))
            if value[0] == 'committed' and not idle_commit.done():
                idle_commit.set_result(None)
        owner.receipt = observe
        session = Session(id='session', trial_id='trial', turns=[])
        owner.ports[1].submit(_snapshot(SessionResultRecord, session, turn_count=0))
        await asyncio.wait_for(idle_commit, 3)
        assert (before + 1, before) in states
        assert owner.committed_records == owner.produced_records == before + 1
        assert read_counts(path)['sessions'] == 1
        port = owner.ports[0]
        port.unfinished_tasks = port.headroom_limit
        waiting = asyncio.create_task(port.wait_for_headroom())
        await asyncio.sleep(0)
        owner.process.kill()
        with pytest.raises(RuntimeError):
            await asyncio.wait_for(waiting, 3)
        assert owner.token.is_cancelled()
    finally:
        await owner.close()


async def test_disconnect_during_stop_fails_instead_of_hanging():
    owner = Owner(CancellationToken(), 100, 0, 0, 'multi-values')
    owner.started.set_result(None)
    owner.stopping = True
    stopping = asyncio.create_task(owner.call(0, 'stop', ()))
    await asyncio.sleep(0)
    owner.disconnected('child died during stop')
    with pytest.raises(RuntimeError, match='child died'):
        await asyncio.wait_for(stopping, 1)


async def test_startup_failure_reaps_child_and_threads(tmp_path):
    from perf_benchmark.core.models import Run
    from perf_benchmark.plugins.metrics.standard import StandardMetrics
    from perf_benchmark.plugins.saver.sqlite import SQLiteSaver
    parent = tmp_path / 'not-a-directory'
    parent.write_text('fixture')
    owner = Owner(CancellationToken(), 100, 0, 0, 'multi-values')
    with pytest.raises(RuntimeError):
        await owner.start(StandardMetrics({}), SQLiteSaver({'path': str(parent / 'db')}),
                          Run(id='run', name='startup failure'), tmp_path, 1)
    assert not owner.process.is_alive()
    assert not owner.receiving.is_alive() and not owner.sending.is_alive()


async def test_cancelled_flush_retains_barrier_until_receipt_or_failure():
    owner = Owner(CancellationToken(), 100, 0, 0, 'multi-values')
    owner.started.set_result(None)
    flushing = asyncio.create_task(owner.ports[0].flush())
    await asyncio.sleep(0)
    flushing.cancel()
    with pytest.raises(asyncio.CancelledError):
        await flushing
    assert len(owner.calls) == 1
    owner.fail('writer failed after caller cancellation')
    await asyncio.sleep(0)
    assert not owner.calls


def test_overlapped_writer_has_only_one_inflight_and_one_staging_batch():
    from concurrent.futures import Future, ThreadPoolExecutor
    from threading import Event
    from benchmarks.process_results import OutputBatch
    writes = []
    def write(rows):
        future = Future()
        writes.append((rows, future))
        return future
    output = OutputBatch(write, 2)
    output.append((1, 2))
    output.append((3,))
    assert output.committed == 0 and output.produced == 3
    assert len(writes) == 1
    entered = Event()
    def fill():
        entered.set()
        output.append((4,))
    with ThreadPoolExecutor(max_workers=1) as producer:
        filling = producer.submit(fill)
        assert entered.wait(1)
        assert not filling.done() and len(writes) == 1
        writes[0][1].set_result(None)
        filling.result(timeout=1)
        assert output.peak == 4 and output.committed == 2
        assert [row for row, _ in writes] == [(1, 2), (3, 4)]
        flushing = producer.submit(output.flush)
        assert not flushing.done()
        writes[1][1].set_result(None)
        flushing.result(timeout=1)
    assert output.committed == output.produced == 4
    assert output.active is None and not output.pending


async def test_sender_coalesces_arrivals_and_control_is_a_barrier():
    import pickle
    from threading import Thread, Event
    owner = Owner(CancellationToken(), 3, 0, 0, 'multi-values')
    sent = []
    arrived = Event()
    class Pipe:
        def send_bytes(self, value):
            sent.append(pickle.loads(value))
            arrived.set()
    owner.reader = Pipe()
    owner.outgoing.put_nowait((0, 'record', 1))
    thread = Thread(target=owner.transmit)
    thread.start()
    try:
        # A partial frame must wait for additional arrivals, not use get_nowait.
        await asyncio.sleep(.01)
        assert not sent
        owner.outgoing.put_nowait((0, 'record', 2))
        future = asyncio.get_running_loop().create_future()
        owner.outgoing.put_nowait((0, 'barrier', (future, ())))
        assert await asyncio.to_thread(arrived.wait, 1)
        assert sent == [(1, [(0, 'record', 1), (0, 'record', 2), (0, 'barrier', ())])]
    finally:
        owner.outgoing.put_nowait(None)
        await asyncio.to_thread(thread.join, 1)
    assert not thread.is_alive()
