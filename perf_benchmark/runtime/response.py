"""Shared framing and bounded off-loop protocol decoding."""

from __future__ import annotations

import asyncio
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass, field
import os
import math
from queue import Full, Queue
from threading import BoundedSemaphore, Event, Lock
from _thread import LockType
from time import perf_counter_ns
from typing import Protocol

from perf_benchmark.core.errors import ProtocolError
from perf_benchmark.pipeline.measurement import ResponseTrace
from perf_benchmark.runtime.http import ReceivedChunk
from perf_benchmark.runtime.sse import SSEDecoder

CHUNK_QUEUE_CAPACITY = 8192


class StreamDecoderOverloaded(RuntimeError):
    pass


class IncompleteResponse(ProtocolError):
    pass


@dataclass(frozen=True, slots=True)
class OutputProgress:
    output_chars: int | None = None
    terminal: bool = False
    audio_ms: float | None = None


@dataclass(slots=True)
class Playback:
    """Continuous simulated playback, bounded by received audio duration."""

    received_ms: float = 0
    played_ms: float = 0
    started_ns: int | None = None
    stopped_ns: int | None = None
    lock: LockType = field(default_factory=Lock, repr=False)

    def offer(self, duration_ms, received_ns):
        if not math.isfinite(duration_ms) or duration_ms < 0:
            raise ValueError("audio duration must be finite and nonnegative")
        with self.lock:
            self.played_ms = self._position(received_ns)
            self.started_ns = received_ns
            self.received_ms += duration_ms

    def stop(self, at_ns):
        with self.lock:
            if self.stopped_ns is None:
                self.stopped_ns = at_ns if at_ns is not None else perf_counter_ns()

    def _position(self, at_ns):
        if self.started_ns is None:
            return 0.0
        end = min(at_ns, self.stopped_ns) if self.stopped_ns is not None else at_ns
        return min(self.received_ms, self.played_ms + max(0.0, (end - self.started_ns) / 1e6))

    @property
    def consumed_ms(self):
        with self.lock:
            return self._position(perf_counter_ns())


@dataclass(frozen=True, slots=True)
class DecodedContent:
    continuation_payload: bytes | None = None
    output_chars: int = 0
    usage: dict[str, int] = field(default_factory=dict)
    finish_reason: str | None = None
    continuation_valid: bool = True
    output_kind: str = "text"
    error: Exception | None = None


class ResponseDecoder(Protocol):
    def feed(self, frame) -> OutputProgress | None: ...
    def finish(self, termination: str) -> DecodedContent: ...


@dataclass(frozen=True, slots=True)
class DecodedResponse:
    trace: ResponseTrace
    content: DecodedContent
    completed_ns: int | None
    error: BaseException | None


class _DecodeState:
    def __init__(
        self,
        turn_id,
        attempt,
        decoder,
        mode,
        terminal,
        on_terminal,
        signal,
        playback,
        drain_after_signal,
    ):
        self.turn_id, self.attempt, self.decoder = turn_id, attempt, decoder
        self.mode, self.terminal, self.on_terminal = mode, terminal, on_terminal
        self.signal = signal
        self.playback, self.drain_after_signal = playback, drain_after_signal
        self.framing = SSEDecoder() if mode == "sse" else None
        self.body = bytearray()
        self.samples = []
        self.last_received_ns = None
        self.error = None

    def feed(self, chunk):
        if self.terminal.is_set() or self.error is not None or not chunk.data:
            return
        self.last_received_ns = chunk.received_ns
        try:
            if self.mode == "json":
                self.body.extend(chunk.data)
            else:
                frames = self.framing.feed(chunk) if self.framing else (chunk,)
                for frame in frames:
                    if (
                        self.signal.applied_ns is not None
                        and not self.drain_after_signal
                        and frame.received_ns > self.signal.applied_ns
                    ):
                        break
                    progress = self.decoder.feed(frame)
                    if progress is None:
                        continue
                    if progress.audio_ms is not None:
                        self.playback.offer(progress.audio_ms, frame.received_ns)
                    if progress.output_chars is not None:
                        count = len(self.samples) + 1
                        self.samples.append((count, frame.received_ns, progress.output_chars))
                        self.signal.observe(count, frame.received_ns)
                    if progress.terminal:
                        self.last_received_ns = frame.received_ns
                        self.terminal.set()
                        self.on_terminal()
                        break
        except Exception as exc:
            self.error = exc
            self.terminal.set()
            self.on_terminal()

    def finish(self, termination):
        content = DecodedContent()
        self.playback.stop(self.signal.applied_ns or self.last_received_ns)
        if self.signal.reason is not None:
            termination = "failed" if self.signal.action == "fail" else "cancelled"
        try:
            if self.framing:
                self.framing.finish()
            if self.error is None and self.mode == "json" and termination == "succeeded":
                if self.last_received_ns is None:
                    raise ProtocolError("empty JSON response")
                self.decoder.feed(ReceivedChunk(bytes(self.body), self.last_received_ns))
        except Exception as exc:
            self.error = self.error or exc
        finally:
            self.body.clear()
        try:
            value = self.decoder.finish(termination if self.error is None else "failed")
            if not isinstance(value, DecodedContent):
                raise TypeError("ResponseDecoder.finish must return DecodedContent")
            content = value
            self.error = self.error or content.error
        except Exception as exc:
            self.error = self.error or exc
        return DecodedResponse(
            ResponseTrace(self.turn_id, tuple(self.samples), self.attempt),
            content,
            self.last_received_ns,
            self.error,
        )


class StreamDecoderHandle:
    def __init__(self, pool, shard, token, terminal, result):
        self.pool, self.shard, self.token = pool, shard, token
        self.terminal, self.result = terminal, result
        self.closed = False

    def offer(self, chunk):
        if self.closed:
            raise RuntimeError("stream decoder handle is closed")
        self.pool._offer(self.shard, self.token, chunk)

    async def finish(self, termination="succeeded"):
        if not self.closed:
            self.closed = True
            self.pool._control(self.shard, ("finish", self.token, termination))
        return await asyncio.shield(asyncio.wrap_future(self.result))


class StreamDecoderPool:
    def __init__(self, worker_count: int | None = None):
        if worker_count is not None and (
            isinstance(worker_count, bool) or not isinstance(worker_count, int) or worker_count <= 0
        ):
            raise ValueError("decoder_workers must be a positive integer")
        self.worker_count = worker_count or max(1, os.cpu_count() or 1)
        self.chunk_slots = BoundedSemaphore(CHUNK_QUEUE_CAPACITY)
        self.queues = [
            Queue()
            for _ in range(self.worker_count)
        ]
        self.executor = ThreadPoolExecutor(
            max_workers=self.worker_count,
            thread_name_prefix="perf-stream-decoder",
        )
        self.workers = [self.executor.submit(self._work, queue) for queue in self.queues]
        self.next_token = 0
        self.closed = False
        self.rejection = None

    def open(
        self,
        turn_id,
        *,
        attempt,
        decoder,
        mode,
        on_terminal,
        signal,
        playback=None,
        drain_after_signal=False,
    ):
        if self.closed:
            raise RuntimeError("stream decoder pool is closed")
        token = self.next_token
        self.next_token += 1
        shard = token % self.worker_count
        terminal, result = Event(), Future()
        state = _DecodeState(
            turn_id,
            attempt,
            decoder,
            mode,
            terminal,
            on_terminal,
            signal,
            playback or Playback(),
            drain_after_signal,
        )
        self._control(shard, ("open", token, state, result))
        return StreamDecoderHandle(self, shard, token, terminal, result)

    def _offer(self, shard, token, chunk):
        if self.closed:
            raise RuntimeError("stream decoder pool is closed")
        if not self.chunk_slots.acquire(blocking=False):
            self.rejection = StreamDecoderOverloaded(
                "stream decoder queue is full; measurement is invalid"
            )
            raise self.rejection
        try:
            self.queues[shard].put_nowait(("chunk", token, chunk))
        except Full as exc:
            self.chunk_slots.release()
            self.rejection = StreamDecoderOverloaded(
                "stream decoder shard is full; measurement is invalid"
            )
            raise self.rejection from exc

    def _control(self, shard, item):
        self.queues[shard].put_nowait(item)

    async def close(self):
        if self.closed:
            return
        self.closed = True
        for queue in self.queues:
            queue.put_nowait(("stop",))
        await asyncio.to_thread(self.executor.shutdown, True)
        for worker in self.workers:
            worker.result()
        if self.rejection is not None:
            raise self.rejection

    def _work(self, queue):
        states = {}
        while True:
            item = queue.get()
            try:
                kind = item[0]
                if kind == "stop":
                    return
                token = item[1]
                if kind == "open":
                    states[token] = (item[2], item[3])
                elif kind == "chunk":
                    try:
                        states[token][0].feed(item[2])
                    finally:
                        self.chunk_slots.release()
                elif kind == "finish":
                    state, result = states.pop(token)
                    result.set_result(state.finish(item[2]))
            except BaseException as exc:
                for _, result in states.values():
                    if not result.done():
                        result.set_exception(exc)
                raise
            finally:
                queue.task_done()
