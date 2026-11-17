"""Calibrate in-process Rust HTTP client overhead against a fixed mock schedule.

The mock emits the first content event at 50 ms and later content events every
10 ms. Client TTFT and ITL use the same read-clock differences as the formal
metrics: first content timestamp minus request start, then adjacent content
timestamps. This script does not change those clocks. ``stripped_ms`` subtracts
the calibrated p50 overhead and is an estimate annotation only.

The 1 ms C1 and 28 ms C1000 limits are local p50 performance budgets. They are
not timing-formula tolerances or portable guarantees for every development host.
The cited upstream experiment reports mean TTFT errors of 294.42 ms for Python
and 28.08 ms for Rust under a different workload; those means do not define our
p50 TTFT or ITL limits. A budget miss, including an unfixed host IP-delivery
stall, is not a formal-clock or formula failure, and this report does not claim
that host root cause is fixed. Real-time acceptance stays opt-in through
PERF_BENCHMARK_PERFORMANCE_GUARDRAILS. Client intervals read sample index 0 as
received_ns on the unified (received_ns, delta_chars, output_components) row.

    uv run python -m benchmarks.client_overhead
    uv run python -m benchmarks.client_overhead --concurrency 1
    uv run python -m benchmarks.client_overhead --annotate measured.json --calibration report.json
"""
from __future__ import annotations

import argparse
import asyncio
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
import errno
import heapq
import json
import math
from pathlib import Path
import selectors
import socket
from statistics import fmean
import threading
from time import perf_counter_ns

SCHEDULE_TTFT_MS = 50.0
SCHEDULE_ITL_MS = 10.0
CONTENT_EVENTS = 4
# Post-#69 unified output row. Index 0 is the read clock; index 1 is not.
_RECEIVED_NS_INDEX = 0
_OUTPUT_SAMPLE_WIDTH = 3
CONCURRENCY_1_ERROR_LIMIT_MS = 1.0
_SPIN_WINDOW_NS = 2_000_000
# Keep the existing local budgets; external mean TTFT measurements are not limits.
CONCURRENCY_1000_TTFT_ERROR_LIMIT_MS = 28.0
CONCURRENCY_1000_ITL_ERROR_LIMIT_MS = 28.0
_UPSTREAM_REFERENCE_URL = (
    "https://github.com/vllm-project/vllm-bench/blob/"
    "f3131823f167aa1e6f31a48be1ae15a18667a534/bench-overhead/README.md"
)
_SUMMARY_KEYS = ("mean_ms", "p50_ms", "p99_ms")

_CONTENT = (
    b'data: {"id":"cal","object":"chat.completion.chunk","choices":[{"index":0,'
    b'"delta":{"content":"A"}}]}\n\n'
)
_LAST = (
    b'data: {"id":"cal","object":"chat.completion.chunk","choices":[{"index":0,'
    b'"delta":{"content":"A"},"finish_reason":"stop"}],"usage":{"prompt_tokens":8,'
    b'"completion_tokens":4,"total_tokens":12}}\n\n'
)
_DONE = b"data: [DONE]\n\n"
REQUEST_BODY = b'{"model":"mock-model","stream":true,"messages":[{"role":"user","content":"hi"}]}'
_ANNOTATION = (
    "stripped_ms subtracts calibrated client overhead from the measured summary. "
    "Formal TTFT, ITL, TPOT, and E2E stay on the client read clock."
)


def percentile(values: Sequence[float], fraction: float) -> float:
    ordered = sorted(values)
    if not ordered:
        raise ValueError("percentile requires values")
    if not 0 <= fraction <= 1:
        raise ValueError("fraction must be between 0 and 1")
    rank = (len(ordered) - 1) * fraction
    low = math.floor(rank)
    high = math.ceil(rank)
    if low == high:
        return float(ordered[low])
    weight = rank - low
    return float(ordered[low] * (1 - weight) + ordered[high] * weight)


def summary(values: Sequence[float]) -> dict[str, float | int]:
    if not values:
        raise ValueError("summary requires values")
    return {
        "n": len(values),
        "mean_ms": fmean(values),
        "p50_ms": percentile(values, 0.50),
        "p99_ms": percentile(values, 0.99),
        "min_ms": min(values),
        "max_ms": max(values),
    }


def error_vs_schedule(measured: Mapping[str, float], schedule_ms: float) -> dict[str, float]:
    return {key: float(measured[key]) - schedule_ms for key in _SUMMARY_KEYS}


def annotate(measured: Mapping[str, float], schedule_ms: float) -> dict[str, object]:
    """Shift a measured summary by its p50 error against the mock schedule."""
    overhead = float(measured["p50_ms"]) - schedule_ms
    return {
        "measured_ms": {key: float(measured[key]) for key in _SUMMARY_KEYS},
        "client_overhead_ms": overhead,
        "stripped_ms": {key: float(measured[key]) - overhead for key in _SUMMARY_KEYS},
        "availability": "estimated",
        "formal_metric": "unchanged",
        "note": _ANNOTATION,
    }


def strip_overhead(measured_ms: float, overhead_ms: float) -> dict[str, object]:
    """Annotate one latency value by subtracting a calibrated client overhead."""
    if not math.isfinite(measured_ms) or not math.isfinite(overhead_ms):
        raise ValueError("measured_ms and overhead_ms must be finite")
    return {
        "measured_ms": measured_ms,
        "client_overhead_ms": overhead_ms,
        "stripped_ms": measured_ms - overhead_ms,
        "availability": "estimated",
        "formal_metric": "unchanged",
        "note": _ANNOTATION,
    }


def overhead_from_report(
    report: Mapping[str, object], concurrency: int | None = None,
) -> dict[str, float]:
    if "ttft_overhead_ms" in report and "itl_overhead_ms" in report:
        return {
            "ttft_overhead_ms": float(report["ttft_overhead_ms"]),
            "itl_overhead_ms": float(report["itl_overhead_ms"]),
        }
    levels = report.get("levels")
    if not isinstance(levels, list) or not levels:
        raise ValueError("calibration report has no levels")
    chosen = levels
    if concurrency is not None:
        chosen = [
            level for level in levels
            if isinstance(level, Mapping) and level.get("concurrency") == concurrency
        ]
    if not chosen or not isinstance(chosen[0], Mapping):
        raise ValueError("calibration report has no matching level")
    errors = chosen[0].get("error_vs_schedule_ms")
    if not isinstance(errors, Mapping):
        raise ValueError("calibration level has no schedule error")
    return {
        "ttft_overhead_ms": float(errors["ttft"]["p50_ms"]),
        "itl_overhead_ms": float(errors["itl"]["p50_ms"]),
    }


def annotate_measurement(
    measured: Mapping[str, object], calibration: Mapping[str, object],
) -> dict[str, object]:
    overhead = overhead_from_report(calibration)
    return {
        "kind": "client-overhead-annotation-v1",
        "formal_metric": "unchanged",
        "ttft": strip_overhead(float(measured["ttft_ms"]), overhead["ttft_overhead_ms"]),
        "itl": strip_overhead(float(measured["itl_ms"]), overhead["itl_overhead_ms"]),
    }


def _http_chunk(payload: bytes) -> bytes:
    return f"{len(payload):x}\r\n".encode("ascii") + payload + b"\r\n"


_FRAMES = tuple(_http_chunk(frame) for frame in ((_CONTENT,) * (CONTENT_EVENTS - 1) + (_LAST,)))
_TAIL = _http_chunk(_DONE) + b"0\r\n\r\n"
_RESPONSE_HEAD = (
    b"HTTP/1.1 200 OK\r\n"
    b"Content-Type: text/event-stream\r\n"
    b"Cache-Control: no-cache\r\n"
    b"Transfer-Encoding: chunked\r\n"
    b"\r\n"
)


class _Ledger:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.by_id: dict[str, tuple[int, list[float]]] = {}
        self.connections = 0

    def add_connection(self) -> None:
        with self._lock:
            self.connections += 1

    def connections_accepted(self) -> int:
        with self._lock:
            return self.connections

    def add(self, request_id: str, origin_ns: int, emits_ms: Sequence[float]) -> None:
        with self._lock:
            self.by_id[request_id] = origin_ns, list(emits_ms)

    def take(self) -> tuple[dict[str, tuple[int, list[float]]], int]:
        with self._lock:
            snapshot = self.by_id
            self.by_id = {}
            return snapshot, self.connections


class _Conn:
    def __init__(self, sock: socket.socket, ident: int) -> None:
        self.sock = sock
        self.ident = ident
        self.buf = bytearray()
        self.out = bytearray()
        self.phase = "headers"
        self.body_left = 0
        self.chunk_left = 0
        self.request_id = ""
        self.origin = 0
        self.next_frame = 0
        self.emits: list[float] = []
        self.busy = False
        self.blocked = ""
        self.token = 0
        self.closed = False


class _Mock:
    """One timed loop. A thread per connection misses the 50 ms schedule at conc=1000."""

    def __init__(self, ledger: _Ledger) -> None:
        self.ledger = ledger
        self._sel = selectors.DefaultSelector()
        self._heap: list[tuple[int, int, int]] = []
        self._conns: dict[int, _Conn] = {}
        self._ident = 0
        wake_read, wake_write = socket.socketpair()
        self._wake_read, self._wake_write = wake_read, wake_write
        for sock in (wake_read, wake_write):
            sock.setblocking(False)
        listen = socket.socket()
        listen.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        listen.bind(("127.0.0.1", 0))
        listen.listen(4096)
        listen.setblocking(False)
        self._listen = listen
        self.port = listen.getsockname()[1]
        self._sel.register(listen, selectors.EVENT_READ, None)
        self._sel.register(wake_read, selectors.EVENT_READ, wake_read)
        self._thread = threading.Thread(target=self._run, name="client-overhead-mock", daemon=True)

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        deadline = perf_counter_ns() + 5_000_000_000
        try:
            self._wake_write.send(b"x")
        except OSError:
            pass
        self._thread.join(timeout=5)
        connections = tuple(self._conns.values())
        for conn in connections:
            try:
                conn.sock.shutdown(socket.SHUT_WR)
            except OSError:
                pass
        thread_stuck = self._thread.is_alive()
        recv_timed_out = False
        unexpected_data = False
        for conn in connections:
            remaining = (deadline - perf_counter_ns()) / 1e9
            if remaining <= 0:
                recv_timed_out = True
            else:
                try:
                    conn.sock.settimeout(remaining)
                    unexpected_data |= bool(conn.sock.recv(1))
                except TimeoutError:
                    recv_timed_out = True
                except OSError:
                    pass
            self._drop(conn)
        for sock in (self._listen, self._wake_read, self._wake_write):
            try:
                self._sel.unregister(sock)
            except (KeyError, ValueError):
                pass
            sock.close()
        self._sel.close()
        if thread_stuck or recv_timed_out or unexpected_data:
            reasons = []
            if thread_stuck:
                reasons.append("mock thread still running")
            if recv_timed_out:
                reasons.append("timed out waiting for peer EOF")
            if unexpected_data:
                reasons.append("unexpected bytes during peer shutdown")
            raise RuntimeError(
                "calibration peer did not finish its TCP shutdown: " + "; ".join(reasons)
            )

    def _run(self) -> None:
        while True:
            timeout = self._wait_timeout()
            if timeout == 0:
                self._fire()
                continue
            events = self._sel.select(timeout)
            self._fire()
            stop = False
            for key, mask in events:
                if key.data is self._wake_read:
                    stop = True
                    continue
                if key.fileobj is self._listen:
                    self._accept()
                    continue
                conn = key.data
                if conn.closed:
                    continue
                if mask & selectors.EVENT_READ:
                    self._read(conn)
                if not conn.closed and mask & selectors.EVENT_WRITE:
                    self._writable(conn)
            self._fire()
            if stop:
                return

    def _wait_timeout(self) -> float:
        if not self._heap:
            return 0.2
        remaining = self._heap[0][0] - perf_counter_ns()
        if remaining <= _SPIN_WINDOW_NS:
            while self._heap and self._heap[0][0] > perf_counter_ns():
                pass
            return 0
        # Leave the whole spin window available when the selector wakes late.
        return min(0.2, max(0.0, (remaining - _SPIN_WINDOW_NS) / 1e9))

    def _accept(self) -> None:
        while True:
            try:
                sock, _ = self._listen.accept()
            except BlockingIOError:
                return
            self.ledger.add_connection()
            try:
                sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            except OSError as error:
                reset = error.errno == errno.ECONNRESET
                try:
                    # macOS reports EINVAL here when the peer reset before accept.
                    if error.errno == errno.EINVAL:
                        reset = sock.getsockopt(socket.SOL_SOCKET, socket.SO_ERROR) == errno.ECONNRESET
                except OSError:
                    pass
                finally:
                    sock.close()
                if reset:
                    continue
                raise
            sock.setblocking(False)
            self._ident += 1
            conn = _Conn(sock, self._ident)
            self._conns[conn.ident] = conn
            self._sel.register(sock, selectors.EVENT_READ, conn)

    def _read(self, conn: _Conn) -> None:
        try:
            data = conn.sock.recv(65536)
        except (BlockingIOError, InterruptedError):
            return
        except OSError:
            self._drop(conn)
            return
        if not data:
            self._drop(conn)
            return
        conn.buf += data
        if len(conn.buf) > 1_048_576:
            self._drop(conn)
            return
        self._maybe_start(conn)

    def _maybe_start(self, conn: _Conn) -> None:
        if conn.busy or conn.closed or not self._take_request(conn):
            return
        conn.busy = True
        conn.origin = perf_counter_ns()
        conn.next_frame = 0
        conn.emits = []
        conn.blocked = ""
        conn.out += _RESPONSE_HEAD
        self._flush(conn)
        self._arm(conn, conn.origin + int(SCHEDULE_TTFT_MS * 1_000_000))

    def _take_request(self, conn: _Conn) -> bool:
        while True:
            if conn.phase == "headers":
                mark = conn.buf.find(b"\r\n\r\n")
                if mark < 0:
                    return False
                head = bytes(conn.buf[:mark]).decode("iso-8859-1")
                del conn.buf[: mark + 4]
                fields = {}
                for line in head.split("\r\n")[1:]:
                    name, _, value = line.partition(":")
                    fields[name.strip().lower()] = value.strip()
                conn.request_id = fields.get("x-request-id", "")
                if "chunked" in fields.get("transfer-encoding", "").lower():
                    conn.phase = "chunk-size"
                else:
                    conn.phase = "body"
                    conn.body_left = int(fields.get("content-length", "0") or 0)
            if conn.phase == "body":
                if len(conn.buf) < conn.body_left:
                    return False
                del conn.buf[: conn.body_left]
                conn.phase = "headers"
                return True
            if conn.phase == "chunk-size":
                mark = conn.buf.find(b"\r\n")
                if mark < 0:
                    return False
                size = int(bytes(conn.buf[:mark]).split(b";", 1)[0], 16)
                del conn.buf[: mark + 2]
                if size == 0:
                    conn.phase = "chunk-trailer"
                    continue
                conn.chunk_left = size
                conn.phase = "chunk-data"
            if conn.phase == "chunk-data":
                if len(conn.buf) < conn.chunk_left:
                    return False
                del conn.buf[: conn.chunk_left]
                conn.phase = "chunk-end"
            if conn.phase == "chunk-end":
                if len(conn.buf) < 2:
                    return False
                del conn.buf[:2]
                conn.phase = "chunk-size"
            if conn.phase == "chunk-trailer":
                mark = conn.buf.find(b"\r\n")
                if mark < 0:
                    return False
                line = bytes(conn.buf[:mark])
                del conn.buf[: mark + 2]
                if line == b"":
                    conn.phase = "headers"
                    return True

    def _arm(self, conn: _Conn, when_ns: int) -> None:
        conn.token += 1
        heapq.heappush(self._heap, (when_ns, conn.ident, conn.token))

    def _fire(self) -> None:
        now = perf_counter_ns()
        while self._heap and self._heap[0][0] <= now:
            _, ident, token = heapq.heappop(self._heap)
            conn = self._conns.get(ident)
            if conn is None or conn.closed or token != conn.token or conn.blocked:
                continue
            self._emit(conn)

    def _emit(self, conn: _Conn) -> None:
        if conn.next_frame >= CONTENT_EVENTS:
            return
        conn.out += _FRAMES[conn.next_frame]
        conn.next_frame += 1
        self._flush(conn)
        if conn.closed:
            return
        if conn.out:
            conn.blocked = "frame"
            return
        self._after_frame(conn)

    def _after_frame(self, conn: _Conn) -> None:
        conn.emits.append((perf_counter_ns() - conn.origin) / 1e6)
        if conn.next_frame < CONTENT_EVENTS:
            target = conn.origin + int(
                (SCHEDULE_TTFT_MS + conn.next_frame * SCHEDULE_ITL_MS) * 1_000_000
            )
            self._arm(conn, target)
            return
        # Publish the four content emit facts before [DONE]/EOF can make the
        # client settle and snapshot the ledger, including a partial tail write.
        self.ledger.add(conn.request_id, conn.origin, conn.emits)
        conn.out += _TAIL
        self._flush(conn)
        if conn.closed:
            return
        if conn.out:
            conn.blocked = "tail"
            return
        self._finish(conn)

    def _writable(self, conn: _Conn) -> None:
        self._flush(conn)
        if conn.closed or conn.out or not conn.blocked:
            return
        kind = conn.blocked
        conn.blocked = ""
        if kind == "frame":
            self._after_frame(conn)
        elif kind == "tail":
            self._finish(conn)

    def _finish(self, conn: _Conn) -> None:
        conn.emits = []
        conn.busy = False
        conn.blocked = False
        conn.next_frame = 0
        self._interest(conn)
        self._maybe_start(conn)

    def _flush(self, conn: _Conn) -> None:
        while conn.out:
            try:
                sent = conn.sock.send(conn.out)
            except (BlockingIOError, InterruptedError):
                break
            except OSError:
                self._drop(conn)
                return
            if sent <= 0:
                break
            del conn.out[:sent]
        if not conn.closed:
            self._interest(conn)

    def _interest(self, conn: _Conn) -> None:
        mode = selectors.EVENT_READ
        if conn.out:
            mode |= selectors.EVENT_WRITE
        try:
            self._sel.modify(conn.sock, mode, conn)
        except (KeyError, ValueError):
            pass

    def _drop(self, conn: _Conn) -> None:
        if conn.closed:
            return
        conn.closed = True
        conn.token += 1
        self._conns.pop(conn.ident, None)
        try:
            self._sel.unregister(conn.sock)
        except (KeyError, ValueError):
            pass
        conn.sock.close()


@contextmanager
def mock_server(ledger: _Ledger):
    server = _Mock(ledger)
    server.start()
    try:
        yield server.port
    finally:
        server.stop()


def _command(url: str, request_id: str) -> dict[str, object]:
    return {
        "url": url,
        "method": "POST",
        "headers": {
            "Content-Type": "application/json",
            "Content-Length": str(len(REQUEST_BODY)),
            "X-Request-Id": request_id,
        },
        "session_id": "client-overhead",
        "connection_scope": "trial",
        "verify_ssl": False,
        "body_length": len(REQUEST_BODY),
        "stream": True,
        "retain": False,
        "timeout": 30.0,
        "notify_start": False,
        "expectations": {},
        "plan": {"after_outputs": None, "after_first_output_ms": None, "action": "cancel"},
    }


async def _wave(trial, url: str, count: int, concurrency: int, ids: Iterator[str]):
    from perf_benchmark import _native

    limiter = asyncio.Semaphore(concurrency)
    request_ids = [next(ids) for _ in range(count)]

    async def once(request_id: str):
        async with limiter:
            body = _native.PreparedBody((REQUEST_BODY,), len(REQUEST_BODY))
            handle = trial.submit(body, _command(url, request_id))
            try:
                return request_id, await handle.result()
            finally:
                await handle.settled()

    return await asyncio.gather(*(once(request_id) for request_id in request_ids))


def _received_ns(sample: object) -> int | str:
    """Read the post-#69 clock. Index 0 is received_ns; index 1 is delta_chars."""
    if isinstance(sample, (str, bytes)) or not isinstance(sample, Sequence):
        return "content sample must be a received_ns, delta_chars, output_components triple"
    if len(sample) != _OUTPUT_SAMPLE_WIDTH:
        return "content sample must be a received_ns, delta_chars, output_components triple"
    received = sample[_RECEIVED_NS_INDEX]
    if isinstance(received, bool) or not isinstance(received, int):
        return "content sample index 0 is not an integer received_ns"
    return received


def _client_intervals(result) -> tuple[float, list[float]] | str:
    if result.status != "succeeded" or result.started_ns is None:
        return result.error or result.status
    if len(result.samples) != CONTENT_EVENTS:
        return f"expected {CONTENT_EVENTS} content events, got {len(result.samples)}"
    usage = result.usage
    if not isinstance(usage, Mapping) or usage.get("completion_tokens") != CONTENT_EVENTS:
        return "usage completion_tokens does not match the mock schedule"
    times: list[int] = []
    for sample in result.samples:
        received = _received_ns(sample)
        if isinstance(received, str):
            return received
        times.append(received)
    ttft = (times[0] - result.started_ns) / 1e6
    intervals = [(right - left) / 1e6 for left, right in zip(times, times[1:])]
    return ttft, intervals


def _performance_gate(
    concurrency: int,
    ttft_error_p50: float | None,
    itl_error_p50: float | None,
    failed: int,
) -> dict[str, object]:
    if failed or ttft_error_p50 is None or itl_error_p50 is None:
        return {"passed": False, "rule": "every warmup and measured request must produce TTFT and ITL"}
    if concurrency == 1:
        passed = (
            abs(ttft_error_p50) < CONCURRENCY_1_ERROR_LIMIT_MS
            and abs(itl_error_p50) < CONCURRENCY_1_ERROR_LIMIT_MS
        )
        return {
            "passed": passed,
            "rule": "local C1 budget: absolute p50 TTFT and ITL errors are each under 1 ms",
            "absolute_ttft_p50_error_limit_ms": CONCURRENCY_1_ERROR_LIMIT_MS,
            "absolute_itl_p50_error_limit_ms": CONCURRENCY_1_ERROR_LIMIT_MS,
        }
    if concurrency >= 1000:
        passed = (
            ttft_error_p50 < CONCURRENCY_1000_TTFT_ERROR_LIMIT_MS
            and abs(itl_error_p50) < CONCURRENCY_1000_ITL_ERROR_LIMIT_MS
        )
        return {
            "passed": passed,
            "rule": (
                "local C1000 budget: p50 TTFT error and absolute p50 ITL error are each under 28 ms"
            ),
            "ttft_p50_error_limit_ms": CONCURRENCY_1000_TTFT_ERROR_LIMIT_MS,
            "absolute_itl_p50_error_limit_ms": CONCURRENCY_1000_ITL_ERROR_LIMIT_MS,
        }
    return {"passed": True, "rule": "recorded without a fixed acceptance gate"}


def _intervals(emits: Sequence[float]) -> list[float]:
    return [right - left for left, right in zip(emits, emits[1:])]


def _checked_intervals(result, server_record) -> tuple[float, list[float]] | str:
    parsed = _client_intervals(result)
    if isinstance(parsed, str):
        return parsed
    if server_record is None or len(server_record[1]) != CONTENT_EVENTS:
        return "mock did not record an emit time for the request"
    return parsed


async def measure_level(
    trial, url: str, ledger: _Ledger, concurrency: int, requests: int, ids: Iterator[str],
) -> dict[str, object]:
    if concurrency < 1 or requests < 1:
        raise ValueError("concurrency and requests must be positive")
    connections_before = ledger.connections_accepted()
    warmup_results = await _wave(trial, url, concurrency, concurrency, ids)
    warmup_server, _ = ledger.take()
    warmup_records = len(warmup_server)
    warmup_failures = [
        f"{request_id}: {parsed}" for request_id, result in warmup_results
        if isinstance(parsed := _checked_intervals(result, warmup_server.get(request_id)), str)
    ]
    del warmup_results, warmup_server
    results = await _wave(trial, url, requests, concurrency, ids)
    server_by_id, connections = ledger.take()
    ttft: list[float] = []
    itl: list[float] = []
    server_ttft: list[float] = []
    server_itl: list[float] = []
    paired_ttft: list[float] = []
    paired_itl: list[float] = []
    before_origin: list[float] = []
    after_emit_marker: list[float] = []
    failures: list[str] = []
    for request_id, result in results:
        server_record = server_by_id.get(request_id)
        parsed = _checked_intervals(result, server_record)
        if isinstance(parsed, str):
            failures.append(f"{request_id}: {parsed}")
            continue
        origin_ns, emits = server_record
        client_ttft, client_itl = parsed
        received_ns = result.samples[0][_RECEIVED_NS_INDEX]
        before_origin.append((origin_ns - result.started_ns) / 1e6)
        after_emit_marker.append((received_ns - origin_ns) / 1e6 - emits[0])
        server_gaps = _intervals(emits)
        ttft.append(client_ttft)
        itl.extend(client_itl)
        server_ttft.append(emits[0])
        server_itl.extend(server_gaps)
        paired_ttft.append(client_ttft - emits[0])
        paired_itl.extend(left - right for left, right in zip(client_itl, server_gaps))
    level: dict[str, object] = {
        "concurrency": concurrency,
        "measured_requests": requests,
        "warmup_requests": concurrency,
        "warmup_failed": len(warmup_failures),
        "warmup_failure_samples": warmup_failures[:8],
        "failed": len(failures),
        "failure_samples": failures[:8],
        "server": {
            "warmup_requests": warmup_records,
            "requests": len(server_by_id),
            "connections_seen": connections - connections_before,
        },
    }
    if not ttft or not itl or not server_ttft or not server_itl:
        level["performance_gate"] = _performance_gate(concurrency, None, None,
                                                      len(failures) + len(warmup_failures) or 1)
        return level
    client = {"ttft": summary(ttft), "itl": summary(itl)}
    server = {"ttft": summary(server_ttft), "itl": summary(server_itl)}
    errors = {
        "ttft": error_vs_schedule(client["ttft"], SCHEDULE_TTFT_MS),
        "itl": error_vs_schedule(client["itl"], SCHEDULE_ITL_MS),
    }
    level.update({
        "client_ms": client,
        "server_emit_ms": server,
        "ttft_phase_ms": {
            "request_start_to_mock_origin": summary(before_origin),
            "first_emit_marker_to_client_read": summary(after_emit_marker),
        },
        "error_vs_schedule_ms": errors,
        "client_overhead_vs_server_emit_ms": {
            "ttft": summary(paired_ttft),
            "itl": summary(paired_itl),
        },
        "annotation": {
            "ttft": annotate(client["ttft"], SCHEDULE_TTFT_MS),
            "itl": annotate(client["itl"], SCHEDULE_ITL_MS),
        },
        "performance_gate": _performance_gate(
            concurrency, errors["ttft"]["p50_ms"], errors["itl"]["p50_ms"],
            len(failures) + len(warmup_failures),
        ),
    })
    return level


def _default_requests(concurrency: int, requests: int | None) -> int:
    if requests is not None:
        return requests
    return 8 if concurrency == 1 else concurrency


async def calibrate(concurrencies: Sequence[int], requests: int | None = None) -> dict[str, object]:
    from itertools import count

    from perf_benchmark import _native

    ledger = _Ledger()
    levels = []
    ids = (str(number) for number in count())
    trial = _native.create_trial("openai-chat")
    try:
        # Complete the peer's FIN exchange before dropping the idle client pool.
        with mock_server(ledger) as port:
            url = f"http://127.0.0.1:{port}/v1/chat/completions"
            for concurrency in concurrencies:
                levels.append(await measure_level(
                    trial, url, ledger, concurrency, _default_requests(concurrency, requests), ids,
                ))
    finally:
        await trial.close()
    return {
        "kind": "client-overhead-calibration-v2",
        "schedule": {
            "ttft_ms": SCHEDULE_TTFT_MS,
            "itl_ms": SCHEDULE_ITL_MS,
            "content_events": CONTENT_EVENTS,
        },
        "client": "in-process Rust HTTP executor (openai-chat)",
        "formal_metrics": "unchanged",
        "reference": {
            "source": "vllm-bench",
            "url": _UPSTREAM_REFERENCE_URL,
            "concurrency": 1000,
            "mean_ttft_error_ms": {"python": 294.42, "rust": 28.08},
            "note": (
                "Upstream means come from a 4-core x86_64 Linux VM with output length 100. "
                "They are not our p50 TTFT or ITL budgets and are not measured by this report."
            ),
        },
        "improvement_path": (
            "Formal TTFT and ITL stay on the Rust read clock. Performance gates apply local "
            "p50 budgets; compare complete repeated runs on the same host and workload. "
            "The upstream mean TTFT reference is not a p50 acceptance threshold. "
            "p99 fields keep the tail. "
            "The gap includes connection setup, request delivery/dispatch and client reads; "
            "paired server emits do not isolate server dispatch waiting. No formula is changed. "
            "A local budget miss, including an unfixed host IP-delivery stall, is not a "
            "formal-clock or formula failure, and this report does not claim that host "
            "root cause is fixed."
        ),
        "levels": levels,
        "performance_passed": all(bool(level["performance_gate"]["passed"]) for level in levels),
    }


def _load_json(path: Path) -> Mapping[str, object]:
    value = json.loads(path.read_text())
    if not isinstance(value, dict):
        raise ValueError(f"{path} must contain a JSON object")
    return value


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--concurrency", action="append", type=int, dest="concurrencies")
    parser.add_argument("--requests", type=int)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--annotate", type=Path, help="JSON object with ttft_ms and itl_ms")
    parser.add_argument("--calibration", type=Path, help="calibration report or overhead object")
    args = parser.parse_args(argv)
    if (args.annotate is None) != (args.calibration is None):
        parser.error("--annotate and --calibration are used together")
    if args.annotate is not None and args.calibration is not None:
        annotated = annotate_measurement(_load_json(args.annotate), _load_json(args.calibration))
        text = json.dumps(annotated, indent=2)
        if args.output is not None:
            args.output.write_text(text + "\n")
        else:
            print(text)
        return 0
    concurrencies = args.concurrencies or [1, 1000]
    report = asyncio.run(calibrate(concurrencies, args.requests))
    text = json.dumps(report, indent=2)
    if args.output is not None:
        args.output.write_text(text + "\n")
    else:
        print(text)
    return 0 if report["performance_passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
