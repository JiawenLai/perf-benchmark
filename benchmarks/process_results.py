"""Diagnostic single-mailbox result owner. Not a production execution mode.

Mixed lifecycle/fact messages share FIFO ordering. Consumption receipts release
input credits; output-record watermarks and explicit barriers confirm commits.
A thread sends bounded batches and a thread receives receipts, so neither pipe
I/O nor serialization runs on the request event loop. No process-pool Futures.
"""
import asyncio
import gc
from contextlib import ExitStack
from concurrent.futures import ThreadPoolExecutor
from dataclasses import fields
from io import BytesIO
import multiprocessing as mp
import pickle
from operator import attrgetter
from queue import SimpleQueue, Empty
from threading import Lock, Thread
from time import perf_counter, perf_counter_ns, thread_time
from types import MappingProxyType, SimpleNamespace

from perf_benchmark import _native
from perf_benchmark.pipeline.results.async_writer import BatchWriterOverloaded
from perf_benchmark.pipeline.results.metrics import MetricsRuntime, _MetricProcessor
from perf_benchmark.pipeline.results.saver import SaverRuntime, _snapshot
from perf_benchmark.pipeline.contracts.results import RunRecord, SessionResultRecord
from perf_benchmark.pipeline.results.measurement import AttemptFact, OccupancyFact, SessionFact, TurnFact
from perf_benchmark.pipeline.context import MetricsContext, SaverContext
from perf_benchmark.runtime.cancellation import CancellationToken


def mapping(value):
    return MappingProxyType(value)


_FIELDS = {kind: tuple(field.name for field in fields(kind)) for kind in (
    OccupancyFact, AttemptFact, TurnFact, SessionFact, SessionResultRecord,
)}
_VALUES = {kind: attrgetter(*names) for kind, names in _FIELDS.items()}


def fact_record(kind, values):
    if kind is SessionResultRecord:
        return kind(**dict(zip(_FIELDS[kind], values)))
    return kind(*values)


class Encoder(pickle.Pickler):
    def reducer_override(self, value):
        if type(value) is MappingProxyType:
            return mapping, (dict(value),)
        if isinstance(value, _native.OutputSamples):
            return _native.OutputSamples, (bytes(value),)
        if type(value) in _VALUES:
            return fact_record, (type(value), _VALUES[type(value)](value))
        return NotImplemented


def send(pipe, value, encoded=None):
    buffer = BytesIO()
    Encoder(buffer, protocol=5).dump(value)
    if encoded is not None:
        encoded(buffer.tell())
    pipe.send_bytes(buffer.getbuffer())
    return buffer.tell()


class OutputBatch:
    """One SQLite batch in flight plus one staging batch; no write queue."""
    def __init__(self, write, batch_size):
        self.write, self.batch_size = write, batch_size
        self.pending = []
        self.active = None
        self.active_records = ()
        self.produced = self.committed = self.peak = 0
        self.deadline = None

    def reap(self, wait=False):
        if self.active is not None and (wait or self.active.done()):
            self.active.result()
            self.committed += len(self.active_records)
            self.active, self.active_records = None, ()

    def append(self, records):
        for record in records:
            if not self.pending:
                self.deadline = perf_counter() + .1
            self.pending.append(record)
            self.produced += 1
            self.peak = max(self.peak, len(self.pending) + len(self.active_records))
            if len(self.pending) == self.batch_size:
                self.dispatch()

    def remaining_wait(self):
        self.reap()
        if self.deadline is not None:
            return max(0., self.deadline - perf_counter())
        return .1 if self.active is not None else None

    def dispatch(self):
        if self.pending:
            self.reap(wait=True)
            self.active_records = tuple(self.pending)
            self.active = self.write(self.active_records)
            self.pending.clear()
            self.deadline = None
            self.reap()

    def flush(self):
        self.dispatch()
        self.reap(wait=True)


def child(pipe, setup):
    import dill
    metrics_plugin, saver_plugin, run, base_dir, seed, batch_size, cache_kib, checkpoint_pages, sql_mode = dill.loads(setup)
    token = CancellationToken()
    resources = ExitStack()
    resources.callback(pipe.close)
    writer = ThreadPoolExecutor(max_workers=1, thread_name_prefix="result-sqlite")
    resources.callback(writer.shutdown)
    stats = dict(frames=0, facts=0, metric_batches=0, metric_seconds=0., metric_cpu=0.,
                 records=0, commits=0, partial_commits=0, storage_seconds=0., storage_cpu=0., decode_seconds=0.)
    def write(records):
        if not records:
            return
        started, cpu = perf_counter(), thread_time()
        sink.write_batch(records)
        stats['storage_seconds'] += perf_counter() - started
        stats['storage_cpu'] += thread_time() - cpu
        stats['records'] += len(records)
        stats['last_commit_ns'] = perf_counter_ns()
        stats['commits'] += 1
        stats['partial_commits'] += len(records) < batch_size
    publication = SaverRuntime.__new__(SaverRuntime)
    publication.run = run
    output = OutputBatch(lambda records: writer.submit(write, records), batch_size)
    publication.writer = SimpleNamespace(submit_many=output.append)
    consumed = 0
    def watermarks():
        output.reap()
        return (consumed, output.produced, output.committed)
    try:
        processor = _MetricProcessor(metrics_plugin.create_backend(seed=seed))
        resources.callback(processor.close)
        def open_sink():
            sink = saver_plugin.create_backend(run, SaverContext(base_dir, token))
            try:
                configure_sink(sink)
                return sink
            except BaseException:
                sink.close()
                raise

        def configure_sink(sink):
            sink.open()
            if cache_kib:
                sink.connection.execute(f"PRAGMA cache_size=-{int(cache_kib)}")
            if checkpoint_pages:
                sink.connection.execute(f"PRAGMA wal_autocheckpoint={int(checkpoint_pages)}")
            from benchmarks.result_diagnostics import TimedConnection
            from perf_benchmark.plugins.saver import sqlite
            sink.connection = TimedConnection(sink.connection)
            encode = sqlite._encode_row
            stats['encoding_cpu'] = stats['encoding_seconds'] = 0.
            def timed_encode(row, kind=None):
                started, cpu = perf_counter(), thread_time()
                result = encode(row, kind)
                stats['encoding_cpu'] += thread_time() - cpu
                stats['encoding_seconds'] += perf_counter() - started
                return result
            sqlite._encode_row = timed_encode
            if sql_mode == 'executemany':
                from collections import defaultdict
                def write_many(records):
                    rows = defaultdict(list)
                    for record in records:
                        kind, payload = sqlite._database_row(run.id, record)
                        rows[kind].append(sqlite._encode_row(payload, kind))
                    with sink.connection:
                        for kind, (prefix, placeholders, suffix) in sink.statements.items():
                            if rows[kind]:
                                sink.connection.executemany(prefix + placeholders + suffix, rows[kind])
                sink.write_batch = write_many
        sink = writer.submit(open_sink).result()
        resources.callback(lambda: writer.submit(sink.close).result())
        processor.open()
        gc.disable()
        send(pipe, ('ready', sink.artifact))
        while True:
            timeout = output.remaining_wait()
            if timeout is not None and not pipe.poll(timeout):
                output.flush()
                send(pipe, ('committed', watermarks()))
                continue
            payload = pipe.recv_bytes()
            started = perf_counter()
            seq, messages = pickle.loads(payload)
            stats['decode_seconds'] += perf_counter() - started
            stats['frames'] += 1
            if seq != consumed + 1:
                raise ValueError('non-contiguous input sequence')
            counts = [0, 0]
            facts = []
            fact_sessions = set()
            replies = []
            def flush_facts():
                if facts:
                    started, cpu = perf_counter(), thread_time()
                    computed = processor.write_batch(tuple(facts))
                    stats['metric_seconds'] += perf_counter() - started
                    stats['metric_cpu'] += thread_time() - cpu
                    stats['facts'] += len(facts)
                    stats['metric_batches'] += 1
                    if computed is not None:
                        publication.write_results(computed)
                    stats['last_fact_consumed_ns'] = perf_counter_ns()
                    facts.clear()
                    fact_sessions.clear()
            stopping = False
            for channel, command, value in messages:
                if command == 'record':
                    counts[channel] += 1
                    if channel == 0:
                        facts.append(value)
                        if isinstance(value, SessionFact):
                            fact_sessions.add(value.id)
                        elif isinstance(value, TurnFact):
                            fact_sessions.add(value.session_id)
                    else:
                        # Independent Session starts commute with buffered facts;
                        # same-identity updates and all controls remain barriers.
                        if not (isinstance(value, SessionResultRecord)
                                and value.status in ('pending', 'running')
                                and value.id not in fact_sessions):
                            flush_facts()
                        output.append((value,))
                else:
                    flush_facts()
                    output.flush()
                    if command == 'stop':
                        stopping = True
                        stats['output_pending_peak'] = output.peak
                        stats['sql_seconds'] = dict(sink.connection.seconds)
                        stats['sql_cpu'] = dict(sink.connection.cpu_seconds)
                        stats['sql_calls'] = dict(sink.connection.calls)
                        replies.append(stats)
                    elif command == 'barrier':
                        replies.append(None)
                    elif channel == 0:
                        replies.append(getattr(processor.backend, command)(*value))
                    elif command == 'finalize':
                        writer.submit(sink.finalize, *value).result()
                        stats['last_commit_ns'] = perf_counter_ns()
                        replies.append(None)
                    else:
                        raise ValueError('unknown storage command')
            flush_facts()
            if output.remaining_wait() == 0:
                output.flush()
            consumed = seq
            send(pipe, ('consumed', seq, counts, replies, watermarks()))
            if stopping:
                break
    except BaseException as error:
        try:
            send(pipe, ('error', type(error).__name__ + ': ' + str(error)))
        except (OSError, EOFError):
            pass
    finally:
        resources.close()


class Commands:
    def __getattr__(self, name):
        def command(*args):
            raise RuntimeError('remote command must be awaited through writer.call')
        command.__name__ = name
        return command


class Port:
    def __init__(self, owner, channel):
        self.owner, self.channel = owner, channel
        self.error = self.rejection = None
        self.queue = self
        self.maxsize, self.headroom_limit = 8192, 2048
        self.submitted = self.written = self.wait_calls = 0
        self.waiter_seconds = 0.
        self.unfinished_tasks = 0
        self.ready = asyncio.Event()
        self.batch_size = owner.batch_size
        self.backend = Commands()

    def configure(self, capacity, headroom):
        if self.unfinished_tasks or not 2 * self.batch_size < capacity or not 1 <= headroom <= capacity - 2 * self.batch_size:
            raise ValueError('configure idle port with room for two output batches')
        self.maxsize, self.headroom_limit = capacity, headroom
        return self.snapshot

    def snapshot(self):
        return dict(submitted=self.submitted, written=self.written, queued=self.qsize(),
                    outstanding=self.qsize(), wait_calls=self.wait_calls, waiter_seconds=self.waiter_seconds,
                    ipc_bytes_in_flight=self.owner.bytes_in_flight,
                    produced_records=self.owner.produced_records, committed_records=self.owner.committed_records,
                    pending_output_records=self.owner.output_pending)

    def qsize(self):
        return self.unfinished_tasks + (self.owner.output_pending if self.channel == 1 else 0)

    def submit(self, item):
        self.submit_many((item,))

    def submit_many(self, items):
        if self.owner.error:
            raise RuntimeError(self.owner.error)
        # Reserve one child staging batch plus the batch currently being written. A delayed receipt must never create hidden capacity.
        reserved = 2 * self.batch_size if self.channel == 1 else 0
        if self.unfinished_tasks + len(items) + reserved > self.maxsize:
            self.rejection = BatchWriterOverloaded('result owner capacity exceeded')
            self.owner.fail(str(self.rejection))
            raise self.rejection
        self.unfinished_tasks += len(items)
        self.submitted += len(items)
        for item in items:
            self.owner.outgoing.put_nowait((self.channel, 'record', item))

    async def wait_for_headroom(self):
        started = None
        try:
            while self.qsize() >= self.headroom_limit:
                if self.owner.error:
                    raise RuntimeError(self.owner.error)
                if started is None:
                    started = perf_counter()
                    self.wait_calls += 1
                self.ready.clear()
                await self.ready.wait()
            if self.owner.error:
                raise RuntimeError(self.owner.error)
        finally:
            if started is not None:
                self.waiter_seconds += perf_counter() - started

    async def call(self, function, *args, after_error=False):
        return await self.owner.call(self.channel, function.__name__, args)

    async def flush(self):
        await self.owner.call(self.channel, 'barrier', ())

    async def close(self):
        await self.flush()

    def enable_diagnostics(self):
        from perf_benchmark.pipeline.contracts.observation import WriterSnapshot
        return lambda: WriterSnapshot(self.qsize(), 0, 0, 0)


class Owner:
    def __init__(self, token, batch_size, cache_kib, checkpoint_pages, sql_mode):
        self.token, self.batch_size = token, batch_size
        self.cache_kib = cache_kib
        self.checkpoint_pages = checkpoint_pages
        self.sql_mode = sql_mode
        self.loop = asyncio.get_running_loop()
        # Port credits bound queued + in-flight records. SimpleQueue provides
        # the same blocking notification without a second Python lock/condition
        # and task counter for each fact; receipts alone release the credits.
        self.outgoing = SimpleQueue()
        self.error = None
        self.stopping = self.stop_confirmed = False
        self.stop_future = None
        self.receiving = self.sending = None
        self.pending = {}
        self.frame_sizes = {}
        self.ipc_lock = Lock()
        self.bytes_in_flight = 0
        self.calls = set()
        self.started = self.loop.create_future()
        self.stats = dict(sender_cpu=0., send_seconds=0., bytes=0, frames=0, output_capacity_reservation=2 * batch_size)
        self.consumed_sequence = self.produced_records = self.committed_records = self.output_pending = 0
        self.ports = (Port(self, 0), Port(self, 1))

    async def start(self, metrics_plugin, saver_plugin, run, base_dir, seed):
        import dill
        self.reader, remote = mp.get_context('spawn').Pipe()
        self.process = mp.get_context('spawn').Process(target=child, args=(remote, dill.dumps(
            (metrics_plugin, saver_plugin, _snapshot(RunRecord, run), base_dir, seed, self.batch_size, self.cache_kib, self.checkpoint_pages, self.sql_mode))))
        try:
            self.process.start()
            remote.close()
            self.receiving = Thread(target=self.receive, daemon=True)
            self.sending = Thread(target=self.transmit, daemon=True)
            self.receiving.start()
            self.sending.start()
            return await asyncio.wait_for(asyncio.shield(self.started), 30)
        except BaseException as error:
            remote.close()
            self.fail(str(error) or type(error).__name__)
            self.started.exception()
            await self.close()
            raise

    def transmit(self):
        seq = 0
        try:
            while True:
                first = self.outgoing.get()
                if first is None:
                    return
                batch = [first]
                deadline = perf_counter() + .1
                while len(batch) < self.batch_size and batch[-1][1] == 'record':
                    try:
                        item = self.outgoing.get(timeout=max(0., deadline - perf_counter()))
                    except Empty:
                        break
                    if item is None:
                        self.outgoing.put_nowait(None)
                        break
                    batch.append(item)
                seq += 1
                futures = [item[2][0] for item in batch if item[1] != 'record']
                messages = [(c, command, value if command == 'record' else value[1]) for c, command, value in batch]
                self.pending[seq] = futures
                started, cpu = perf_counter(), thread_time()
                def encoded(size):
                    with self.ipc_lock:
                        self.frame_sizes[seq] = size
                        self.bytes_in_flight += size
                        self.stats['ipc_bytes_peak'] = max(self.stats.get('ipc_bytes_peak', 0), self.bytes_in_flight)
                size = send(self.reader, (seq, messages), encoded)
                self.stats['sender_cpu'] += thread_time() - cpu
                self.stats['send_seconds'] += perf_counter() - started
                self.stats['bytes'] += size
                self.stats['frames'] += 1
        except BaseException as error:
            self.loop.call_soon_threadsafe(self.fail, str(error))

    def receive(self):
        try:
            while True:
                value = pickle.loads(self.reader.recv_bytes())
                self.loop.call_soon_threadsafe(self.receipt, value)
        except (OSError, EOFError) as error:
            self.loop.call_soon_threadsafe(self.disconnected, str(error) or 'result owner disconnected')

    def disconnected(self, reason):
        if not self.stop_confirmed:
            self.fail(reason)

    def receipt(self, value):
        if value[0] == 'ready':
            if not self.started.done():
                self.started.set_result(value[1])
        elif value[0] == 'error':
            self.fail(value[1])
        elif value[0] in ('consumed', 'committed'):
            seq, produced, committed = value[-1]
            expected = self.consumed_sequence + (value[0] == 'consumed')
            if (seq != expected or produced < self.produced_records
                    or committed < self.committed_records or committed > produced
                    or produced - committed > 2 * self.batch_size):
                self.fail('invalid result watermarks')
                return
            if value[0] == 'consumed':
                _, receipt_seq, counts, replies, _ = value
                pending = self.pending.get(seq)
                if (receipt_seq != seq or pending is None or len(replies) != len(pending)
                        or len(counts) != 2 or any(type(count) is not int or not 0 <= count <= port.unfinished_tasks
                                                  for port, count in zip(self.ports, counts))):
                    self.fail('invalid consumption receipt')
                    return
            self.consumed_sequence, self.produced_records, self.committed_records = seq, produced, committed
            self.output_pending = produced - committed
            self.stats['watermarks'] = dict(consumed_sequence=seq, produced_records=produced,
                                            committed_records=committed, pending_records=self.output_pending)
            if value[0] == 'consumed':
                _, seq, counts, replies, _ = value
                with self.ipc_lock:
                    self.bytes_in_flight -= self.frame_sizes.pop(seq, 0)
                for port, count in zip(self.ports, counts):
                    port.unfinished_tasks -= count
                    port.written += count
                for future, result in zip(self.pending.pop(seq), replies):
                    if future is self.stop_future:
                        self.stop_confirmed = True
                    if not future.done():
                        future.set_result(result)
            for port in self.ports:
                if port.qsize() < port.headroom_limit:
                    port.ready.set()
        else:
            self.fail('invalid result receipt')

    def fail(self, error):
        if self.error is not None:
            return
        self.error = error
        self.token.cancel(error)
        for port in self.ports:
            port.error = RuntimeError(error)
            port.ready.set()
        for future in (self.started, *self.calls):
            if not future.done():
                future.set_exception(RuntimeError(error))

    async def call(self, channel, name, args):
        if self.error:
            raise RuntimeError(self.error)
        future = self.loop.create_future()
        if name == 'stop':
            self.stop_future = future
        self.calls.add(future)
        def completed(done):
            self.calls.discard(done)
            if not done.cancelled():
                done.exception()
        future.add_done_callback(completed)
        self.outgoing.put_nowait((channel, name, (future, args)))
        return await asyncio.shield(future)

    async def close(self):
        try:
            if not self.error:
                self.stopping = True
                self.stats['consumer'] = await self.call(0, 'stop', ())
        finally:
            self.outgoing.put_nowait(None)
            if self.process.pid is not None:
                await asyncio.to_thread(self.process.join, 5)
                if self.process.is_alive():
                    self.process.kill()
                    await asyncio.to_thread(self.process.join, 5)
            self.reader.close()
            for thread in (self.receiving, self.sending):
                if thread is not None:
                    await asyncio.to_thread(thread.join, 5)
            if self.process.exitcode not in (None, 0) and self.error is None:
                self.fail(f'result process exited {self.process.exitcode}')
                raise RuntimeError(self.error)


async def cluster(metrics_plugin, saver_plugin, run, ctx, batch_size, cache_kib=0, checkpoint_pages=0, sql_mode="multi-values"):
    owner = Owner(ctx.cancellation, batch_size, cache_kib, checkpoint_pages, sql_mode)
    artifact = await owner.start(metrics_plugin, saver_plugin, run, ctx.base_dir, ctx.seed)
    sink = SaverRuntime.__new__(SaverRuntime)
    sink.run, sink.artifact, sink.backend = run, artifact, Commands()
    sink.writer = owner.ports[1]
    sink.close, sink.flush, sink.wait_for_headroom = sink.writer.close, sink.writer.flush, sink.writer.wait_for_headroom
    sink.enable_diagnostics = sink.writer.enable_diagnostics
    run.artifacts[artifact.kind] = artifact.location
    metrics = MetricsRuntime.__new__(MetricsRuntime)
    metrics.backend, metrics.writer = Commands(), owner.ports[0]
    metrics.ctx, metrics.active_trial = MetricsContext(ctx.cancellation, ctx.seed), None
    metrics.wait_for_results = sink.wait_for_headroom
    metrics.close, metrics.enable_diagnostics = metrics.writer.close, metrics.writer.enable_diagnostics
    return owner, sink, metrics
