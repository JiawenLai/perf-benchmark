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
    owner.receipt(('ack', 1, (100, 0), []))
    assert port.unfinished_tasks == 2100
    assert not port.ready.is_set()
    owner.pending[2] = []
    owner.receipt(('ack', 2, (100, 0), []))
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
    owner = Owner(CancellationToken(), 512, 0, 0, 'multi-values')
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
        assert all(port.unfinished_tasks == 0 for port in owner.ports)
    finally:
        await owner.close()
    stats = owner.stats['consumer']
    assert stats['facts'] == 1100 * 11
    assert stats['metric_batches'] <= stats['frames']
