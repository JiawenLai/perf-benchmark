from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Iterable, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import shutil
import tempfile
from typing import BinaryIO, Literal
from uuid import uuid4

CHUNK_BYTES = 64 * 1024
WRITE_BUFFER_BYTES = 64 * 1024 * 1024
RESPONSE_WRITE_BUFFER_BYTES = 8 * 1024
_WRITE_QUEUE_CHUNKS = WRITE_BUFFER_BYTES // CHUNK_BYTES
_READ_WORKERS = 8
_MAX_PENDING_READS = 32


@dataclass(frozen=True, slots=True)
class PayloadRef:
    value: str
    byte_length: int


@dataclass(slots=True)
class _WriteItem:
    action: Literal["write", "flush", "close", "close_all"]
    path: Path | None
    data: bytes = b""
    done: asyncio.Future[None] | None = None


class _WriteBackend:
    def __init__(self) -> None:
        self.streams: dict[Path, BinaryIO] = {}

    def apply(self, items: list[_WriteItem]) -> None:
        for item in items:
            if item.action == "write":
                assert item.path is not None
                stream = self.streams.get(item.path)
                if stream is None:
                    stream = item.path.open("ab")
                    self.streams[item.path] = stream
                stream.write(item.data)
            elif item.action == "flush":
                assert item.path is not None
                stream = self.streams.get(item.path)
                if stream is not None:
                    stream.flush()
            elif item.action == "close":
                assert item.path is not None
                stream = self.streams.pop(item.path, None)
                if stream is not None:
                    stream.flush()
                    stream.close()
            else:
                for stream in self.streams.values():
                    stream.flush()
                    stream.close()
                self.streams.clear()


def _pread_exact(fd: int, offset: int, length: int) -> bytes:
    parts: list[bytes] = []
    position = offset
    remaining = length
    while remaining:
        part = os.pread(fd, remaining, position)
        if not part:
            raise RuntimeError("payload is truncated")
        parts.append(part)
        position += len(part)
        remaining -= len(part)
    return b"".join(parts)


class ResponsePayloadWriter:
    def __init__(
        self,
        store: PayloadStore,
        token: str,
        path: Path,
        offset: int,
    ) -> None:
        self._store = store
        self._token = token
        self._path = path
        self._offset = offset
        self._length = 0
        self._buffer = bytearray()
        self._closed = False

    async def start(self) -> None:
        await self._append(b'{"role":"assistant","content":"')

    async def write_content(self, text: str) -> None:
        escaped = json.dumps(text, ensure_ascii=False)[1:-1].encode("utf-8")
        await self._append(escaped)

    async def finish(self) -> PayloadRef:
        if self._closed:
            raise RuntimeError("response payload writer is already closed")
        await self._append(b'"}')
        await self._flush_buffer()
        await self._store._barrier("flush", self._path)
        await self._store._commit_response(self._token, self._length)
        self._closed = True
        return PayloadRef(
            f"response:{self._token}:{self._offset}:{self._length}",
            self._length,
        )

    async def abort(self) -> None:
        if not self._closed:
            self._buffer.clear()
            await self._store._barrier("flush", self._path)
            self._closed = True

    async def _append(self, data: bytes) -> None:
        self._length += len(data)
        self._buffer.extend(data)
        while len(self._buffer) >= RESPONSE_WRITE_BUFFER_BYTES:
            part = bytes(self._buffer[:RESPONSE_WRITE_BUFFER_BYTES])
            del self._buffer[:RESPONSE_WRITE_BUFFER_BYTES]
            await self._store._enqueue_write(self._path, part)

    async def _flush_buffer(self) -> None:
        if self._buffer:
            await self._store._enqueue_write(self._path, bytes(self._buffer))
            self._buffer.clear()


class TemporaryPayloadWriter:
    def __init__(self, store, token: str, path: Path) -> None:
        self._store = store
        self._token = token
        self._path = path
        self._length = 0
        self._closed = False

    async def write(self, data: bytes) -> None:
        if self._closed:
            raise RuntimeError("temporary payload writer is already closed")
        for start in range(0, len(data), CHUNK_BYTES):
            part = data[start:start + CHUNK_BYTES]
            await self._store._enqueue_write(self._path, part)
            self._length += len(part)

    async def finish(self) -> PayloadRef:
        if self._closed:
            raise RuntimeError("temporary payload writer is already closed")
        await self._store._barrier("flush", self._path)
        self._closed = True
        return PayloadRef(
            f"temporary:{self._token}:0:{self._length}",
            self._length,
        )

    async def abort(self) -> None:
        if not self._closed:
            await self._store._barrier("close", self._path)
            await self._store._read_call(self._path.unlink, True)
            self._closed = True


class PayloadStore:
    def __init__(self, root: Path | None = None) -> None:
        if root is not None:
            root.mkdir(parents=True, exist_ok=True)
        self.directory = Path(tempfile.mkdtemp(
            prefix="perf-benchmark-payloads-",
            dir=str(root) if root is not None else None,
        ))
        self._requests = self.directory / "requests.bin"
        self._requests.touch()
        self._responses = self.directory / "responses"
        self._responses.mkdir()
        self._temporary = self.directory / "temporary"
        self._temporary.mkdir()
        self._request_lock = asyncio.Lock()
        self._response_lock = asyncio.Lock()
        self._request_size = 0
        self._request_fd: int | None = None
        self._requests_sealed = False
        self._response_sizes: dict[str, int] = {}
        self._write_queue: asyncio.Queue[_WriteItem | None] | None = None
        self._writer_task: asyncio.Task[None] | None = None
        self._writer_error: BaseException | None = None
        self._write_backend = _WriteBackend()
        self._write_executor = ThreadPoolExecutor(
            max_workers=1,
            thread_name_prefix="benchmark-payload-write",
        )
        self._read_executor = ThreadPoolExecutor(
            max_workers=_READ_WORKERS,
            thread_name_prefix="benchmark-payload-read",
        )
        self._read_slots = asyncio.Semaphore(_MAX_PENDING_READS)
        self._closed = False

    async def append(
        self,
        chunks: AsyncIterator[bytes],
    ) -> PayloadRef:
        ref, = await self.append_many((chunks,))
        return ref

    async def append_many(
        self,
        payloads: Iterable[AsyncIterator[bytes]],
    ) -> tuple[PayloadRef, ...]:
        self._ensure_open()
        async with self._request_lock:
            if self._requests_sealed:
                raise RuntimeError("request payload store is sealed")
            refs: list[PayloadRef] = []
            batch_length = 0
            for chunks in payloads:
                offset = self._request_size + batch_length
                length = 0
                async for chunk in chunks:
                    if not isinstance(chunk, bytes):
                        raise TypeError("payload chunks must be bytes")
                    for start in range(0, len(chunk), CHUNK_BYTES):
                        part = chunk[start:start + CHUNK_BYTES]
                        await self._enqueue_write(self._requests, part)
                        length += len(part)
                refs.append(PayloadRef(f"request:{offset}:{length}", length))
                batch_length += length
            self._request_size += batch_length
        return tuple(refs)

    async def seal_requests(self) -> None:
        self._ensure_open()
        async with self._request_lock:
            if self._requests_sealed:
                return
            await self._barrier("close", self._requests)
            self._request_fd = await self._read_call(
                os.open,
                self._requests,
                os.O_RDONLY,
            )
            self._requests_sealed = True

    async def materialize_many(
        self,
        refs: Sequence[PayloadRef],
    ) -> tuple[bytes, ...]:
        self._ensure_open()
        return await self._materialize_uncached(refs)

    async def _materialize_uncached(
        self,
        refs: Sequence[PayloadRef],
    ) -> tuple[bytes, ...]:
        return tuple(await asyncio.gather(*(
            self._materialize_ref(ref) for ref in refs
        )))

    async def _materialize_ref(self, ref: PayloadRef) -> bytes:
        path, offset, length = self._resolve(ref)
        if ref.value.startswith("request:"):
            if self._request_fd is None:
                raise RuntimeError("request payload store is not sealed")
            return await self._read_call(
                _pread_exact,
                self._request_fd,
                offset,
                length,
            )
        data = await self._read_call(_read_range, path, offset, length)
        if len(data) != length:
            raise RuntimeError("payload is truncated")
        return data

    async def response_writer(self, session_id: str) -> ResponsePayloadWriter:
        self._ensure_open()
        token = hashlib.sha256(session_id.encode()).hexdigest()[:24]
        path = self._responses / f"{token}.bin"
        async with self._response_lock:
            offset = self._response_sizes.get(token, 0)
        writer = ResponsePayloadWriter(self, token, path, offset)
        await writer.start()
        return writer

    async def temporary_writer(self) -> TemporaryPayloadWriter:
        self._ensure_open()
        token = uuid4().hex
        return TemporaryPayloadWriter(
            self,
            token,
            self._temporary / f"{token}.bin",
        )

    def read(
        self,
        ref: PayloadRef,
        *,
        chunk_bytes: int = CHUNK_BYTES,
    ) -> AsyncIterator[bytes]:
        if chunk_bytes <= 0 or chunk_bytes > CHUNK_BYTES:
            raise ValueError(f"chunk_bytes must be between 1 and {CHUNK_BYTES}")
        path, offset, length = self._resolve(ref)
        request_fd = self._request_fd if ref.value.startswith("request:") else None
        if ref.value.startswith("request:") and request_fd is None:
            raise RuntimeError("request payload store is not sealed")

        async def generate() -> AsyncIterator[bytes]:
            if request_fd is not None:
                position = offset
                remaining = length
                while remaining:
                    data = await self._read_call(
                        os.pread,
                        request_fd,
                        min(chunk_bytes, remaining),
                        position,
                    )
                    if not data:
                        raise RuntimeError("payload is truncated")
                    position += len(data)
                    remaining -= len(data)
                    yield data
                return
            if length <= CHUNK_BYTES:
                data = await self._read_call(
                    _read_range,
                    path,
                    offset,
                    length,
                )
                if len(data) != length:
                    raise RuntimeError("payload is truncated")
                if data:
                    yield data
                return
            stream = await self._read_call(path.open, "rb")
            try:
                await self._read_call(stream.seek, offset)
                remaining = length
                while remaining:
                    data = await self._read_call(
                        stream.read,
                        min(chunk_bytes, remaining),
                    )
                    if not data:
                        raise RuntimeError("payload is truncated")
                    remaining -= len(data)
                    yield data
            finally:
                await self._read_call(stream.close)

        return generate()

    async def release_session(self, session_id: str) -> None:
        token = hashlib.sha256(session_id.encode()).hexdigest()[:24]
        path = self._responses / f"{token}.bin"
        await self._barrier("close", path)
        async with self._response_lock:
            self._response_sizes.pop(token, None)
        await self._read_call(path.unlink, True)

    async def release(self, ref: PayloadRef) -> None:
        path, _, _ = self._resolve(ref)
        if not ref.value.startswith("temporary:"):
            raise ValueError("only temporary payloads can be released directly")
        await self._barrier("close", path)
        await self._read_call(path.unlink, True)

    async def close(self) -> None:
        if self._closed:
            return
        if self._writer_task is not None:
            try:
                await self._barrier("close_all", None)
            finally:
                assert self._write_queue is not None
                await self._write_queue.put(None)
                await self._writer_task
        if self._request_fd is not None:
            await self._read_call(os.close, self._request_fd)
            self._request_fd = None
        self._write_executor.shutdown(wait=True)
        await self._read_call(shutil.rmtree, self.directory, True)
        self._read_executor.shutdown(wait=True)
        self._closed = True

    async def _commit_response(self, token: str, length: int) -> None:
        async with self._response_lock:
            self._response_sizes[token] = (
                self._response_sizes.get(token, 0) + length
            )

    async def _enqueue_write(self, path: Path, data: bytes) -> None:
        self._ensure_open()
        self._raise_writer_error()
        self._ensure_writer()
        assert self._write_queue is not None
        await self._write_queue.put(_WriteItem("write", path, data))
        self._raise_writer_error()

    async def _barrier(
        self,
        action: Literal["flush", "close", "close_all"],
        path: Path | None,
    ) -> None:
        self._ensure_open()
        self._raise_writer_error()
        self._ensure_writer()
        assert self._write_queue is not None
        done = asyncio.get_running_loop().create_future()
        await self._write_queue.put(_WriteItem(action, path, done=done))
        await done
        self._raise_writer_error()

    def _ensure_writer(self) -> None:
        if self._writer_task is None:
            self._write_queue = asyncio.Queue(maxsize=_WRITE_QUEUE_CHUNKS)
            self._writer_task = asyncio.create_task(
                self._writer_loop(),
                name="payload-writer",
            )

    async def _writer_loop(self) -> None:
        assert self._write_queue is not None
        loop = asyncio.get_running_loop()
        while True:
            first = await self._write_queue.get()
            if first is None:
                self._write_queue.task_done()
                return
            items = [first]
            while len(items) < 64:
                try:
                    item = self._write_queue.get_nowait()
                except asyncio.QueueEmpty:
                    break
                if item is None:
                    self._write_queue.task_done()
                    await self._write_queue.put(None)
                    break
                items.append(item)
            try:
                if self._writer_error is None:
                    await loop.run_in_executor(
                        self._write_executor,
                        self._write_backend.apply,
                        items,
                    )
                error = self._writer_error
            except BaseException as exc:
                self._writer_error = exc
                error = exc
            for item in items:
                if item.done is not None and not item.done.done():
                    if error is None:
                        item.done.set_result(None)
                    else:
                        item.done.set_exception(error)
                self._write_queue.task_done()

    async def _read_call(self, function, *args):
        async with self._read_slots:
            loop = asyncio.get_running_loop()
            return await loop.run_in_executor(
                self._read_executor,
                lambda: function(*args),
            )

    def _raise_writer_error(self) -> None:
        if self._writer_error is not None:
            raise RuntimeError("payload writer failed") from self._writer_error

    def _resolve(self, ref: PayloadRef) -> tuple[Path, int, int]:
        self._ensure_open()
        if not isinstance(ref, PayloadRef):
            raise TypeError("payload reference must be PayloadRef")
        parts = ref.value.split(":")
        try:
            if len(parts) == 3 and parts[0] == "request":
                path = self._requests
                offset, length = int(parts[1]), int(parts[2])
            elif len(parts) == 4 and parts[0] == "response":
                path = self._responses / f"{parts[1]}.bin"
                offset, length = int(parts[2]), int(parts[3])
            elif len(parts) == 4 and parts[0] == "temporary":
                path = self._temporary / f"{parts[1]}.bin"
                offset, length = int(parts[2]), int(parts[3])
            else:
                raise ValueError
        except ValueError as exc:
            raise ValueError("invalid payload reference") from exc
        if offset < 0 or length < 0 or length != ref.byte_length:
            raise ValueError("invalid payload reference")
        return path, offset, length

    def _ensure_open(self) -> None:
        if self._closed:
            raise RuntimeError("payload store is closed")


async def bytes_chunks(data: bytes) -> AsyncIterator[bytes]:
    for start in range(0, len(data), CHUNK_BYTES):
        yield data[start:start + CHUNK_BYTES]


def _read_range(path: Path, offset: int, length: int) -> bytes:
    with path.open("rb") as stream:
        stream.seek(offset)
        return stream.read(length)


__all__ = [
    "CHUNK_BYTES",
    "PayloadRef",
    "PayloadStore",
    "RESPONSE_WRITE_BUFFER_BYTES",
    "ResponsePayloadWriter",
    "TemporaryPayloadWriter",
    "WRITE_BUFFER_BYTES",
    "bytes_chunks",
]
