"""Diagnostic single-mailbox result owner. Not a production execution mode.

Mixed lifecycle/fact messages share FIFO ordering; receipts follow SQLite commit.
A thread sends bounded batches and a thread receives receipts, so neither pipe
I/O nor serialization runs on the request event loop. No process-pool Futures.
"""
import asyncio
import gc
from dataclasses import fields
from io import BytesIO
import multiprocessing as mp
import pickle
from operator import attrgetter
from queue import SimpleQueue, Empty
from threading import Thread
from time import perf_counter, thread_time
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


def send(pipe, value):
    buffer = BytesIO()
    Encoder(buffer, protocol=5).dump(value)
    pipe.send_bytes(buffer.getbuffer())
    return buffer.tell()


def child(pipe, setup):
    import dill
    metrics_plugin, saver_plugin, run, base_dir, seed, batch_size, cache_kib, checkpoint_pages, sql_mode = dill.loads(setup)
    token = CancellationToken()
    processor = _MetricProcessor(metrics_plugin.create_backend(seed=seed))
    sink = saver_plugin.create_backend(run, SaverContext(base_dir, token))
    pending = []
    stats = dict(frames=0, facts=0, metric_batches=0, metric_seconds=0., metric_cpu=0.,
                 records=0, commits=0, storage_seconds=0., storage_cpu=0., decode_seconds=0.)
    def write(records):
        if not records:
            return
        started, cpu = perf_counter(), thread_time()
        sink.write_batch(records)
        stats['storage_seconds'] += perf_counter() - started
        stats['storage_cpu'] += thread_time() - cpu
        stats['records'] += len(records)
        stats['commits'] += 1
    publication = SaverRuntime.__new__(SaverRuntime)
    publication.run = run
    def save(records):
        pending.extend(records)
        while len(pending) >= batch_size:
            write(tuple(pending[:batch_size]))
            del pending[:batch_size]
    publication.writer = SimpleNamespace(submit_many=save)
    try:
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
        def timed_encode(row):
            started, cpu = perf_counter(), thread_time()
            result = encode(row)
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
                    rows[kind].append(sqlite._encode_row(payload))
                with sink.connection:
                    for kind, (prefix, placeholders, suffix) in sink.statements.items():
                        if rows[kind]:
                            sink.connection.executemany(prefix + placeholders + suffix, rows[kind])
            sink.write_batch = write_many
        processor.open()
        gc.disable()
        send(pipe, ('ready', sink.artifact))
        while True:
            payload = pipe.recv_bytes()
            started = perf_counter()
            seq, messages = pickle.loads(payload)
            stats['decode_seconds'] += perf_counter() - started
            stats['frames'] += 1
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
                        save((value,))
                else:
                    flush_facts()
                    if pending:
                        write(tuple(pending))
                        pending.clear()
                    if command == 'stop':
                        stopping = True
                        stats['sql_seconds'] = dict(sink.connection.seconds)
                        stats['sql_cpu'] = dict(sink.connection.cpu_seconds)
                        stats['sql_calls'] = dict(sink.connection.calls)
                        replies.append(stats)
                    elif command == 'barrier':
                        replies.append(None)
                    elif channel == 0:
                        replies.append(getattr(processor.backend, command)(*value))
                    elif command == 'finalize':
                        sink.finalize(*value)
                        replies.append(None)
                    else:
                        raise ValueError('unknown storage command')
            flush_facts()
            if pending:
                write(tuple(pending))
                pending.clear()
            send(pipe, ('ack', seq, counts, replies))
            if stopping:
                break
    except BaseException as error:
        try:
            send(pipe, ('error', type(error).__name__ + ': ' + str(error)))
        except (OSError, EOFError):
            pass
    finally:
        processor.close()
        sink.close()
        pipe.close()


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
        self.maxsize = 8192
        self.unfinished_tasks = 0
        self.ready = asyncio.Event()
        self.batch_size = owner.batch_size
        self.backend = Commands()

    def qsize(self):
        return self.unfinished_tasks

    def submit(self, item):
        self.submit_many((item,))

    def submit_many(self, items):
        if self.owner.error:
            raise RuntimeError(self.owner.error)
        if self.unfinished_tasks + len(items) > self.maxsize:
            self.rejection = BatchWriterOverloaded('result owner capacity exceeded')
            self.owner.fail(str(self.rejection))
            raise self.rejection
        self.unfinished_tasks += len(items)
        for item in items:
            self.owner.outgoing.put_nowait((self.channel, 'record', item))

    async def wait_for_headroom(self):
        while self.unfinished_tasks >= self.maxsize // 4:
            if self.owner.error:
                raise RuntimeError(self.owner.error)
            self.ready.clear()
            await self.ready.wait()
        if self.owner.error:
            raise RuntimeError(self.owner.error)

    async def call(self, function, *args, after_error=False):
        return await self.owner.call(self.channel, function.__name__, args)

    async def flush(self):
        await self.owner.call(self.channel, 'barrier', ())

    async def close(self):
        await self.flush()

    def enable_diagnostics(self):
        from perf_benchmark.pipeline.contracts.observation import WriterSnapshot
        return lambda: WriterSnapshot(self.unfinished_tasks, 0, 0, 0)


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
        self.stopping = False
        self.pending = {}
        self.calls = set()
        self.started = self.loop.create_future()
        self.stats = dict(sender_cpu=0., send_seconds=0., bytes=0, frames=0)
        self.ports = (Port(self, 0), Port(self, 1))

    async def start(self, metrics_plugin, saver_plugin, run, base_dir, seed):
        import dill
        self.reader, remote = mp.get_context('spawn').Pipe()
        self.process = mp.get_context('spawn').Process(target=child, args=(remote, dill.dumps(
            (metrics_plugin, saver_plugin, _snapshot(RunRecord, run), base_dir, seed, self.batch_size, self.cache_kib, self.checkpoint_pages, self.sql_mode))))
        self.process.start()
        remote.close()
        self.receiving = Thread(target=self.receive, daemon=True)
        self.sending = Thread(target=self.transmit, daemon=True)
        self.receiving.start()
        self.sending.start()
        return await asyncio.shield(self.started)

    def transmit(self):
        seq = 0
        try:
            while True:
                first = self.outgoing.get()
                if first is None:
                    return
                batch = [first]
                while len(batch) < self.batch_size:
                    try:
                        item = self.outgoing.get_nowait()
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
                size = send(self.reader, (seq, messages))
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
            if not self.stopping:
                self.loop.call_soon_threadsafe(self.fail, str(error) or 'result owner disconnected')

    def receipt(self, value):
        if value[0] == 'ready':
            if not self.started.done():
                self.started.set_result(value[1])
        elif value[0] == 'error':
            self.fail(value[1])
        else:
            _, seq, counts, replies = value
            for port, count in zip(self.ports, counts):
                port.unfinished_tasks -= count
                if port.unfinished_tasks < max(1, port.maxsize // 4):
                    port.ready.set()
            for future, result in zip(self.pending.pop(seq), replies):
                if not future.done():
                    future.set_result(result)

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
        self.calls.add(future)
        future.add_done_callback(lambda done: None if done.cancelled() else done.exception())
        self.outgoing.put_nowait((channel, name, (future, args)))
        try:
            return await asyncio.shield(future)
        finally:
            self.calls.discard(future)

    async def close(self):
        try:
            if not self.error:
                self.stopping = True
                self.stats['consumer'] = await self.call(0, 'stop', ())
        finally:
            self.outgoing.put_nowait(None)
            await asyncio.to_thread(self.process.join, 5)
            if self.process.is_alive():
                self.process.terminate()
                await asyncio.to_thread(self.process.join)
            self.reader.close()
            await asyncio.to_thread(self.receiving.join, 5)
            await asyncio.to_thread(self.sending.join, 5)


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
