"""Close GuideLLM's shutdown-before-enqueue window and refuse false completion.

The vLLM GSM8K C1 / random C1 family ended 15/16 with process exit 0,
``processing_requests=1``, and 16 HTTP 200 stream starts. Read-only GuideLLM
source shows ``received_callback`` setting shutdown before messaging enqueues
the final tuple, and ``request_updates`` breaking on ``TimeoutError`` once
shutdown is set. This module records that order and drains the receive buffer
after the upstream generator returns. It does not invent a request or a token
count. Trace stamps are ``time.monotonic_ns`` only; the cited ~5.53 s
cross-machine skew is not a latency.

Evidence: ``benchmarks/real_serving_validation_2026_10_28/RESULTS.md``,
``comparison_tables_and_open_issues.md``, ``guidellm_final_update_review.md``.
"""

from __future__ import annotations

import argparse
import asyncio
import importlib.machinery
import json
import os
from pathlib import Path
import queue
import sys
import threading
import time


REASON_PROCESSING = "processing_requests>0 at end; measurement incomplete"
REASON_PROCESSING_UNAVAILABLE = "processing_requests unavailable; measurement incomplete"
REASON_EXIT = "process exit 0 is not full SSE collect or exported successes"
REASON_HTTP = (
    "HTTP200 stream-start count is not full SSE consumption or exported successes"
)
REASON_TRACE = (
    "runtime shutdown ordering trace missing; process exit 0 is not proof of full collect"
)
_DRAIN_WAIT_ENV = "PERF_BENCHMARK_GUIDELLM_DRAIN_WAIT_SECONDS"
_DEFAULT_DRAIN_WAIT_S = 5.0


class OrderTrace:
    """Append-only thread order. Stamps are monotonic, never wall-clock."""

    def __init__(self, path: Path | None = None) -> None:
        self.path = path
        self.events: list[dict] = []
        self._lock = threading.Lock()

    def record(self, event: str, **detail: object) -> dict:
        with self._lock:
            row = {
                "seq": len(self.events),
                "mono_ns": time.monotonic_ns(),
                "thread": threading.current_thread().name,
                "event": event,
            }
            for key, value in detail.items():
                if "wall" in key or "unix" in key:
                    raise ValueError("completion traces must not store wall-clock stamps")
                row[key] = value
            self.events.append(row)
            if self.path is not None:
                with self.path.open("a", encoding="utf-8") as handle:
                    handle.write(json.dumps(row) + "\n")
            return row


def classify_guidellm_completion(
    *,
    expected_requests: int,
    exported_successes: int | None,
    processing_requests: int | None,
    process_exit_code: int | None,
    http200_stream_starts: int | None = None,
) -> dict:
    """Exported rows and a zero processing count are the only complete result."""
    reasons: list[str] = []
    if processing_requests is None:
        reasons.append(REASON_PROCESSING_UNAVAILABLE)
    elif processing_requests > 0:
        reasons.append(REASON_PROCESSING)
    complete = exported_successes == expected_requests and processing_requests == 0
    if process_exit_code == 0 and not complete:
        reasons.append(REASON_EXIT)
    if http200_stream_starts is not None and http200_stream_starts != exported_successes:
        reasons.append(REASON_HTTP)
    return {
        "measurement_complete": complete,
        "expected_requests": expected_requests,
        "exported_successes": exported_successes,
        "processing_requests": processing_requests,
        "process_exit_code": process_exit_code,
        "http200_stream_starts": http200_stream_starts,
        "http200_stream_start_is_not_full_collect": True,
        "process_exit_0_is_not_full_collect": True,
        "reasons": reasons,
    }


def _terminal(index: int, request_count: int) -> dict:
    processed = index + 1
    return {
        "request_index": index,
        "status": "completed",
        "created_requests": request_count,
        "processed_requests": processed,
        "processing_requests": request_count - processed,
    }


def _drain_queue(buffer: queue.Queue, receive_stopped: threading.Event, trace: OrderTrace,
                 yielded: list, max_wait_s: float) -> None:
    deadline = time.monotonic() + max_wait_s
    while True:
        try:
            item = buffer.get_nowait()
        except queue.Empty:
            if receive_stopped.is_set():
                trace.record("drain_stopped_and_empty")
                return
            if time.monotonic() >= deadline:
                trace.record("drain_wait_expired")
                return
            time.sleep(0.001)
            continue
        yielded.append(item)
        trace.record("drain_yield")


def reproduce_shutdown_handoff(output_dir: Path, *, request_count: int = 16,
                               drain: bool = False) -> dict:
    """Replay the cited callback-before-enqueue window for ``request_count``.

    ``drain=False`` is the GuideLLM loop that breaks on timeout after shutdown
    and drops the last tuple. ``drain=True`` waits until that tuple is queued
    and the receive side has stopped. Neither path writes ``benchmarks.json``
    or fills token totals. HTTP 200 stream starts stay at ``request_count``
    on both paths so a short export cannot be repaired from start headers.
    """
    if request_count < 1:
        raise ValueError("request_count must be positive")
    output_dir.mkdir(parents=True)
    trace = OrderTrace()
    updates: queue.Queue = queue.Queue()
    shutdown = threading.Event()
    receive_stopped = threading.Event()
    consumer_blocked = threading.Event()
    decision = threading.Event()
    yielded: list[dict] = []
    errors: list[BaseException] = []
    for index in range(request_count - 1):
        updates.put(_terminal(index, request_count))

    def receive() -> None:
        try:
            if not consumer_blocked.wait(2):
                raise TimeoutError("consumer never blocked for the last update")
            trace.record("shutdown_set_before_enqueue")
            shutdown.set()
            if not decision.wait(2):
                raise TimeoutError("consumer never observed shutdown")
            trace.record("enqueue_last_after_decision")
            updates.put(_terminal(request_count - 1, request_count))
            receive_stopped.set()
            trace.record("receive_stopped")
        except BaseException as exc:  # noqa: BLE001 - surfaced after join
            errors.append(exc)

    def consumer() -> None:
        try:
            while True:
                if len(yielded) == request_count - 1 and not consumer_blocked.is_set():
                    trace.record("consumer_blocked_for_last")
                    consumer_blocked.set()
                try:
                    item = updates.get(timeout=0.05)
                except queue.Empty:
                    trace.record("timeout")
                    if not shutdown.is_set():
                        continue
                    trace.record("shutdown_observed_on_timeout")
                    if not drain:
                        trace.record("legacy_break_on_shutdown_without_drain")
                        decision.set()
                        break
                    decision.set()
                    trace.record("drain_enter")
                    _drain_queue(updates, receive_stopped, trace, yielded, 2.0)
                    break
                yielded.append(item)
                trace.record("yield_upstream")
        except BaseException as exc:  # noqa: BLE001 - surfaced after join
            errors.append(exc)
            decision.set()

    threads = [
        threading.Thread(target=receive, name="receive"),
        threading.Thread(target=consumer, name="consumer"),
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(5)
    alive = [thread.name for thread in threads if thread.is_alive()]
    if alive:
        raise TimeoutError(f"handoff threads still running: {alive}")
    if errors:
        raise errors[0]

    last = yielded[-1] if yielded else None
    processing = None if last is None else last["processing_requests"]
    verdict = classify_guidellm_completion(
        expected_requests=request_count,
        exported_successes=len(yielded),
        processing_requests=processing,
        process_exit_code=0,
        http200_stream_starts=request_count,
    )
    verdict.update({
        "token_counts": None,
        "native_guidellm_report": False,
        "drain": drain,
        "clock": "monotonic_ns",
        "trace": trace.events,
    })
    trace_path = output_dir / "completion-order-trace.jsonl"
    trace_path.write_text("".join(json.dumps(row) + "\n" for row in trace.events), encoding="utf-8")
    (output_dir / "recipe.json").write_text(json.dumps({
        "family": "vLLM GuideLLM GSM8K C1 and random C1",
        "max_requests": request_count,
        "stream": True,
        "warmup": {},
        "cooldown": {},
        "natural_eos": True,
        "ignore_eos": False,
        "drain": drain,
        "native_guidellm_report": False,
        "http200_stream_starts": request_count,
        "clock": "monotonic_ns",
        "preserves_original_native_reports": True,
    }, indent=2) + "\n", encoding="utf-8")
    stored = {key: value for key, value in verdict.items() if key != "trace"}
    stored["trace_path"] = trace_path.name
    (output_dir / "completion-verdict.json").write_text(
        json.dumps(stored, indent=2) + "\n", encoding="utf-8")
    return verdict


def _empty(exc: BaseException) -> bool:
    return isinstance(exc, queue.Empty) or type(exc).__name__ in {"Empty", "QueueEmpty"}


def _drain_wait_s() -> float:
    raw = os.environ.get(_DRAIN_WAIT_ENV)
    if raw is None:
        return _DEFAULT_DRAIN_WAIT_S
    value = float(raw)
    if value <= 0:
        raise ValueError(f"{_DRAIN_WAIT_ENV} must be positive")
    return value


async def _drain_messaging(group: object, trace: OrderTrace) -> None:
    messaging = group.messaging  # type: ignore[attr-defined]
    buffer = messaging.buffer_receive_queue
    stopped = messaging.receive_stopped_event
    if buffer is None or stopped is None:
        trace.record("drain_unavailable")
        return
    deadline = time.monotonic() + _drain_wait_s()
    while True:
        try:
            item = buffer.get_nowait()
        except Exception as exc:
            if not _empty(exc):
                raise
            if stopped.is_set():
                trace.record("drain_stopped_and_empty")
                return
            if time.monotonic() >= deadline:
                trace.record("drain_wait_expired")
                return
            await asyncio.sleep(0.001)
            continue
        trace.record("drain_yield")
        yield item


def wrap_request_updates(original, trace: OrderTrace):
    """Yield upstream updates, then anything enqueued after shutdown broke the loop."""
    async def request_updates(self):
        trace.record("request_updates_enter")
        async for item in original(self):
            trace.record("yield_upstream")
            yield item
        trace.record("upstream_generator_returned")
        async for item in _drain_messaging(self, trace):
            yield item
        trace.record("request_updates_return")

    request_updates._completion_wrapped = True  # type: ignore[attr-defined]
    return request_updates


def wrap_received_callback(original, trace: OrderTrace):
    """Record shutdown set inside the callback, which returns before enqueue."""
    def received_callback(self, update):
        event = getattr(self, "shutdown_event", None)
        before = event is not None and event.is_set()
        result = original(self, update)
        if event is not None and event.is_set() and not before:
            trace.record("shutdown_set_in_callback_before_enqueue")
        return result

    return received_callback


def patch_worker_group_module(module, trace: OrderTrace | None = None) -> OrderTrace:
    trace = trace or OrderTrace()
    updates = module.WorkerProcessGroup.request_updates
    if not getattr(updates, "_completion_wrapped", False):
        module.WorkerProcessGroup.request_updates = wrap_request_updates(updates, trace)
        module.WorkerProcessState.received_callback = wrap_received_callback(
            module.WorkerProcessState.received_callback, trace)
        trace.record("worker_group_patched")
    return trace


class _WorkerGroupPatch:
    def __init__(self, trace: OrderTrace) -> None:
        self.trace = trace

    def find_spec(self, fullname, path, target=None):
        if fullname != "guidellm.scheduler.worker_group":
            return None
        try:
            sys.meta_path.remove(self)
        except ValueError:
            return None
        spec = importlib.machinery.PathFinder.find_spec(fullname, path)
        if spec is None or spec.loader is None:
            return spec
        original = spec.loader.exec_module
        trace = self.trace

        def exec_module(module, original=original, trace=trace):
            original(module)
            patch_worker_group_module(module, trace)

        spec.loader.exec_module = exec_module
        return spec


def install_runtime_coordination() -> OrderTrace:
    """Arm the drain when this interpreter later imports GuideLLM's worker group."""
    raw = os.environ.get("PERF_BENCHMARK_GUIDELLM_COMPLETION_TRACE")
    path = Path(raw) if raw else None
    if path is not None:
        path.parent.mkdir(parents=True, exist_ok=True)
    trace = OrderTrace(path)
    trace.record("coordination_installed")
    if not any(isinstance(finder, _WorkerGroupPatch) for finder in sys.meta_path):
        sys.meta_path.insert(0, _WorkerGroupPatch(trace))
    return trace


def completion_subprocess_env(environment: dict, output_dir: Path) -> dict:
    """Add the coordination hook without changing the historical poll interval."""
    env = dict(environment)
    site = Path(__file__).resolve().parent / "guidellm_completion_site"
    env["PERF_BENCHMARK_GUIDELLM_COMPLETION"] = "1"
    env["PERF_BENCHMARK_GUIDELLM_COMPLETION_TRACE"] = str(
        output_dir / "completion-order-trace.jsonl")
    env[_DRAIN_WAIT_ENV] = environment.get(_DRAIN_WAIT_ENV, str(_DEFAULT_DRAIN_WAIT_S))
    previous = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = str(site) if not previous else os.pathsep.join((str(site), previous))
    return env


def _read_json(path: Path) -> dict | None:
    if not path.is_file():
        return None
    return json.loads(path.read_text(encoding="utf-8"))


def load_order_trace(directory: Path) -> list[dict]:
    path = directory / "completion-order-trace.jsonl"
    if not path.is_file():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]


def ordering_evidence_ok(events: list[dict]) -> bool:
    names = [event.get("event") for event in events]
    handoff = "shutdown_set_before_enqueue" in names and (
        "legacy_break_on_shutdown_without_drain" in names
        or "drain_yield" in names
        or "drain_stopped_and_empty" in names
    )
    live = "worker_group_patched" in names and "request_updates_return" in names
    return handoff or live


def measurement_gaps(view: dict, directory: Path, expected: int) -> tuple[list[str], list[str]]:
    """Failures and missing facts for one GuideLLM comparison directory."""
    completion = view.get("native_completion") or {}
    exported = (view.get("counts") or {}).get("succeeded")
    launch = _read_json(directory / "launch-result.json") or {}
    starts_file = _read_json(directory / "http200-stream-starts.json") or {}
    starts = starts_file.get("http200_stream_starts")
    verdict = classify_guidellm_completion(
        expected_requests=expected,
        exported_successes=exported,
        processing_requests=completion.get("processing_requests"),
        process_exit_code=launch.get("exit_code"),
        http200_stream_starts=starts,
    )
    failures = list(verdict["reasons"])
    missing: list[str] = []
    if verdict["measurement_complete"] and not ordering_evidence_ok(load_order_trace(directory)):
        missing.append(REASON_TRACE)
    return failures, missing


def write_launch_verdict(output_dir: Path, expected_requests: int = 16) -> dict:
    """Read the native report in place and write a sibling verdict."""
    report_path = output_dir / "benchmarks.json"
    exported = None
    processing = None
    if report_path.is_file():
        benchmark = json.loads(report_path.read_text(encoding="utf-8"))["benchmarks"][0]
        exported = len(benchmark["requests"]["successful"])
        processing = benchmark["scheduler_state"].get("processing_requests")
    launch = _read_json(output_dir / "launch-result.json") or {}
    starts_file = _read_json(output_dir / "http200-stream-starts.json") or {}
    verdict = classify_guidellm_completion(
        expected_requests=expected_requests,
        exported_successes=exported,
        processing_requests=processing,
        process_exit_code=launch.get("exit_code"),
        http200_stream_starts=starts_file.get("http200_stream_starts"),
    )
    if verdict["measurement_complete"] and not ordering_evidence_ok(load_order_trace(output_dir)):
        verdict["measurement_complete"] = False
        verdict["reasons"] = [*verdict["reasons"], REASON_TRACE]
    verdict["native_report_rewritten"] = False
    (output_dir / "completion-verdict.json").write_text(
        json.dumps(verdict, indent=2) + "\n", encoding="utf-8")
    return verdict


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--requests", type=int, default=16)
    parser.add_argument("--drain", action="store_true")
    args = parser.parse_args()
    verdict = reproduce_shutdown_handoff(
        args.output, request_count=args.requests, drain=args.drain)
    summary = {key: verdict[key] for key in (
        "measurement_complete", "exported_successes", "processing_requests",
        "process_exit_code", "http200_stream_starts", "token_counts", "drain",
    )}
    summary["reasons"] = verdict["reasons"]
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
