"""Transfer native answer handles to the Run's body store without blocking admission."""

import asyncio
from collections import Counter
from concurrent.futures import ThreadPoolExecutor

import orjson

from perf_benchmark.pipeline.contracts import BodyStoreHandle
from perf_benchmark.pipeline.resources import finish_task


def _encode(handle, metadata):
    try:
        data = bytearray()
        while chunk := handle.read_chunk(65536):
            data.extend(chunk)
        return orjson.dumps({**metadata, "text": data.decode("utf-8")})
    finally:
        handle.release()


class InspectionCapture:
    def __init__(self, store: BodyStoreHandle, protocol: str):
        from perf_benchmark import _native

        self.store = store
        self.protocol = protocol
        settings = store.settings
        self.native_budget = _native.QualityBudget(settings["memory_bytes"], settings["max_body_bytes"])
        self.queue = asyncio.Queue(maxsize=settings["queue_records"])
        self.records = self.size = 0
        self.counters = Counter()
        self.encoder = ThreadPoolExecutor(max_workers=1, thread_name_prefix="inspection-sender")
        self.sender = asyncio.create_task(self._send(), name="inspection-sender")

    def offer(self, trial_id, session_id, turn_id, attempt_no, *, handle, complete, reason,
              finish_reason=None, output_kind=None):
        if handle is None:
            rejection = reason or "no_text"
        elif self.sender.done():
            rejection = "sender_stopped"
        elif self.records >= self.queue.maxsize or self.size + handle.byte_count > self.store.settings["queue_bytes"]:
            rejection = "queue_full"
        else:
            if complete and not reason:
                if output_kind == "non_text":
                    reason = "non_text_output"
                elif self.protocol in {"openai-chat", "openai-completions"} and finish_reason != "stop":
                    if finish_reason in {"tool_calls", "function_call"}:
                        reason = "tool_call"
                    else:
                        complete = False
                        reason = "content_filter" if finish_reason == "content_filter" else "missing_finish_reason"
            size = handle.byte_count
            self.queue.put_nowait((handle, size, dict(
                trial_id=trial_id, turn_id=turn_id, attempt_no=attempt_no,
                protocol=self.protocol, complete=complete, reason=reason,
            )))
            self.records += 1
            self.size += size
            self.counters["peak_queue_records"] = max(self.records, self.counters["peak_queue_records"])
            self.counters["peak_queue_bytes"] = max(self.size, self.counters["peak_queue_bytes"])
            return None
        if handle is not None:
            handle.release()
        self.counters[rejection] += 1
        return rejection

    async def _send(self):
        loop = asyncio.get_running_loop()
        while True:
            handle, size, metadata = await self.queue.get()
            try:
                # Even on cancellation the thread owns release until encoding has finished.
                payload = await finish_task(loop.run_in_executor(self.encoder, _encode, handle, metadata))
                try:
                    status = await self.store.save(payload)
                finally:
                    del payload
                if status != "saved":
                    self.counters["save_" + status] += 1
            except asyncio.CancelledError:
                self.counters["send_interrupted"] += 1
                raise
            except Exception:
                self.counters["send_error"] += 1
            finally:
                self.records -= 1
                self.size -= size
                self.queue.task_done()

    async def close(self):
        self.sender.cancel()
        try:
            await asyncio.gather(self.sender, return_exceptions=True)
        finally:
            while not self.queue.empty():
                handle, _, _ = self.queue.get_nowait()
                handle.release()
                self.counters["send_interrupted"] += 1
                self.queue.task_done()
            self.encoder.shutdown(wait=False)
