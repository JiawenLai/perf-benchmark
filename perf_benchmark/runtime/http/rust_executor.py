"""Python lifecycle bridge to the in-process Rust HTTP executor."""
from __future__ import annotations

import asyncio
from dataclasses import asdict
from time import perf_counter_ns

from perf_benchmark.core.models import freeze_snapshot
from perf_benchmark.pipeline.contracts.executor import AttemptResult
from perf_benchmark.pipeline.results.measurement import ResponseTrace
from perf_benchmark.pipeline.resources import finish_task
from perf_benchmark.runtime.http.request import RequestRuntime


class RustHttpExecutorRuntime(RequestRuntime):
    def __init__(self, plugin, settings, cancellation, protocol: str, quality_capture=None, *,
                 capture_response_frames: bool = False, capture_response_text: bool = False):
        super().__init__(plugin, settings, cancellation)
        self.protocol = protocol
        self.quality_capture = quality_capture
        self.capture_response_frames = capture_response_frames
        self.capture_response_text = capture_response_text
        self.cancellation = cancellation
        self.native = None
        self._background = set()
        self._background_errors = []
        self._opened = False

    async def prepare(self):
        if self._opened or self._close_task is not None:
            raise RuntimeError("Rust runtime must be prepared exactly once")
        self._opened = True
        from perf_benchmark import _native
        for _ in range(3):
            before = perf_counter_ns()
            at = _native.now()
            if not before <= at <= perf_counter_ns():
                raise RuntimeError("Rust and Python do not share the same monotonic clock")
        self.native = _native.create_trial(
            self.protocol, capture_response_frames=self.capture_response_frames,
            capture_response_text=self.capture_response_text,
            quality_budget=self.quality_capture.native_budget if self.quality_capture is not None else None,
        )

    async def _prepare(self, value, spec):
        from perf_benchmark import _native
        if self.quality_capture is not None and self.protocol in {
            "openai-chat", "openai-completions", "openai-responses",
        }:
            if spec.parameters.get("n", 1) != 1:
                raise ValueError("quality capture requires a single candidate")
            with value.payloads.view(value.turn.request_payload_ref) as payload:
                await asyncio.to_thread(_native.validate_single_candidate, self.protocol, payload)
        prepared = await super()._prepare(value, spec)
        try:
            prepared.native_body = _native.PreparedBody(prepared.body.segments, prepared.body.content_length)
            return prepared
        except BaseException:
            await self.release(prepared)
            raise

    async def execute_attempt(self, prepared, signal):
        task = asyncio.current_task()
        assert task is not None
        signal.bind(task.cancel)
        cancelled = False
        failed = False
        try:
            if self.native is None or self._close_task is not None:
                raise RuntimeError("Rust runtime is not open")
            spec = prepared.spec
            handle = self.native.submit(prepared.native_body, {
                "url": spec.url, "method": spec.method,
                "notify_start": signal.started_callback is not None,
                "expectations": spec.response_expectations,
                "headers": {"Content-Type": prepared.body.content_type, **spec.headers},
                "body_length": prepared.body.content_length, "stream": spec.streaming,
                "retain": spec.retain_output, "timeout": self.settings.get("timeout_seconds", 300),
                "plan": asdict(signal.plan), "session_id": prepared.input.session.id,
                "connection_scope": self.settings.get("connection_scope", "session"),
                "verify_ssl": self.settings.get("verify_ssl", False),
            }, cancelled=signal.reason is not None or task.cancelling() > 0)
            prepared.native_attempt = handle
            operation = asyncio.ensure_future(handle.result())
            started = (asyncio.create_task(self._notify_start(handle, signal))
                if signal.started_callback is not None else None)
            cancelled = False
            try:
                value = await asyncio.shield(operation)
                if started is not None:
                    await finish_task(started)
            except asyncio.CancelledError:
                cancelled = True
                handle.cancel()
                try:
                    value = await finish_task(operation)
                except asyncio.CancelledError:
                    value = operation.result()
                if started is not None:
                    try:
                        await finish_task(started)
                    except asyncio.CancelledError:
                        started.result()
            result = AttemptResult(prepared.input.turn.id, prepared.input.attempt,
                                   request_facts=prepared.request_facts)
            result.status = value.status
            result.error, result.error_origin = value.error, value.error_origin
            result.retryable = value.retryable
            result.usage = value.usage
            result.continuation_valid = value.continuation_valid
            continuation = value.continuation
            result.continuation_payload = continuation
            for key in ("trigger_ns", "decision_ns", "applied_ns"):
                setattr(result, key, getattr(value, key))
            request = result.request
            request.attempts, request.response_mode = result.attempt, "stream" if spec.streaming else "non_stream"
            request.started_ns, request.response_completed_ns = value.started_ns, value.completed_ns
            request.http_status, request.output_chars = value.http_status, value.output_chars
            request.finish_reason = value.finish_reason
            request.incomplete_reason = value.incomplete_reason
            request.response_error = value.response_error
            request.response_error_code = value.response_error_code
            request.output_kind = value.output_kind
            samples = value.samples
            if samples:
                request.first_output_ns, request.last_output_ns = samples[0][0], samples[-1][0]
                request.output_event_count = len(samples)
            if result.error_origin == "client" and signal.reason is not None:
                result.error, result.error_origin = signal.reason, signal.origin
                result.trigger_ns, result.decision_ns = signal.trigger_ns, signal.decision_ns
                result.status = "failed" if signal.action == "fail" else "cancelled"
                result.retryable = signal.action == "fail" and result.recoverable
            if self.quality_capture is not None:
                self.quality_capture.offer(
                    self.settings["_trial_id"], prepared.input.session.id, result.turn_id,
                    result.attempt, handle=value.quality_body,
                    complete=value.quality_complete is True,
                    reason=value.quality_reason or ("no_text" if value.quality_complete is None else None),
                )
                result.quality_captured = True
            frame_ns = frame_usage = counts = None
            if self.capture_response_frames:
                frame_ns, frame_usage = value.response_frame_ns, value.response_frame_usage
            if self.capture_response_text:
                frame_usage = freeze_snapshot(frame_usage)
                tokenizing = asyncio.create_task(self._retokenize_response(
                    prepared, value.response_frame_prediction, usage=frame_usage, status=result.status,
                ))
                try:
                    counts = await finish_task(tokenizing)
                except asyncio.CancelledError:
                    # The response clocks are final. Join the reader before releasing its body.
                    cancelled = True
                    counts = tokenizing.result()
            result.trace = ResponseTrace(result.turn_id, samples, result.attempt, frame_ns, frame_usage, counts)
            return result
        except Exception:
            # Settlement is what drops active_count. Join it before the failure
            # becomes visible so callers do not observe a live native task.
            failed = True
            self.cancellation.cancel("native execution failure")
            raise
        finally:
            signal.close()
            settlement = await self.release(prepared)
            if settlement is not None and (cancelled or failed):
                try:
                    await finish_task(settlement)
                except asyncio.CancelledError:
                    settlement.result()

    async def _notify_start(self, handle, signal):
        try:
            at = await handle.started()
            if at is not None:
                signal.started_callback(at)
        except BaseException:
            handle.cancel()
            raise

    async def _retokenize_response(self, prepared, prediction, *, usage, status):
        raise NotImplementedError("response text capture requires a protocol tokenizer")

    def _track(self, task):
        self._background.add(task)
        def finished(value):
            self._background.discard(value)
            if not value.cancelled() and (error := value.exception()) is not None:
                self._background_errors.append(error)
                self.cancellation.cancel("native cleanup failure")
        task.add_done_callback(finished)
        return task

    async def release(self, prepared):
        identity = id(prepared)
        if prepared.release_done:
            return None
        if prepared.release_task is not None:
            return prepared.release_task
        if prepared.native_attempt is None:
            await super().release(prepared)
            prepared.release_done = True
            return None
        self._prepared.pop(identity, None)
        if prepared.native_attempt.settled_done:
            await prepared.close()
            prepared.release_done = True
            return None
        async def finish():
            try:
                await prepared.native_attempt.settled()
            finally:
                await prepared.close()
                prepared.release_done = True
        task = self._track(asyncio.create_task(finish()))
        prepared.release_task = task
        return task

    async def close_session(self, session_id: str):
        if self.native is not None:
            self._track(asyncio.ensure_future(self.native.close_session(session_id)))

    async def _close(self):
        try:
            if self.native is not None:
                await finish_task(asyncio.ensure_future(self.native.close()))
        finally:
            try:
                await super()._close()
            finally:
                if self._background:
                    await finish_task(asyncio.gather(*tuple(self._background), return_exceptions=True))
        if self._background_errors:
            raise self._background_errors[0]
