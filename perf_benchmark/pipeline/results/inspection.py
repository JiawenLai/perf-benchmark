"""Run-scoped handoff of committed inspection verdicts. Only the Saver and Inspector handle stored text."""
from __future__ import annotations

import asyncio
from contextlib import AsyncExitStack, suppress
import logging
from pathlib import Path
from time import monotonic

from perf_benchmark.pipeline.contracts import BodyStoreHandle, BodyStoreSaver, InspectionExporter, InspectionHandle
from perf_benchmark.pipeline.resources import own
from perf_benchmark.pipeline.results.inspection_capture import InspectionCapture
from perf_benchmark.pipeline.results.saver import SaverRuntime
from perf_benchmark.runtime.cancellation import CancellationToken

logger = logging.getLogger("perf_benchmark.inspection")


async def _retry_ipc(call, *args):
    for delay in (0.1, 0.2):
        try:
            return await call(*args)
        except (OSError, RuntimeError):
            await asyncio.sleep(delay)
    return await call(*args)


def inspection_bindings(bindings):
    saver = bindings["saver"].plugin
    inspectors = [plugin for plugin in bindings["exporter"].plugin if isinstance(plugin, InspectionExporter)]
    store = saver if isinstance(saver, BodyStoreSaver) and saver.body_store_enabled else None
    if inspectors and store is None:
        raise ValueError("response inspector requires saver.settings.body_store.enabled")
    if len(inspectors) > 1:
        raise ValueError("only one live response inspector may consume saved bodies")
    return store, next(iter(inspectors), None)


class InspectionRun:
    def __init__(self, run_id: str, sink: SaverRuntime):
        self.run_id = run_id
        self.sink = sink
        self.resources = AsyncExitStack()
        self.body: BodyStoreHandle | None = None
        self.capture: InspectionCapture | None = None
        self.pump: asyncio.Task[None] | None = None
        self.drain_seconds = 15.0
        self.state: str = "startup_failed"

    def _sidecar_failed(self):
        if self.state != "interrupted":
            self.state = "sidecar_failed"

    async def start(self, store: BodyStoreSaver, inspector: InspectionExporter | None, directory: Path,
                    protocol: str = "openai-chat"):
        if inspector is not None:
            self.drain_seconds = inspector.drain_timeout_seconds
            await self.sink.write_run_measurement("response_inspector", {
                "enabled": True, "protocol": protocol, **inspector.inspection_config(),
            })
        self.body = await store.open_body_store(self.run_id, directory)
        own(self.resources, self.body.close)
        if inspector is not None:
            judge = await inspector.start_inspection(self.body.endpoint)
            own(self.resources, judge.close)
            self.capture = InspectionCapture(self.body, protocol)
            self.pump = asyncio.create_task(self._publish(self.body, judge), name="response-inspection-verdicts")
        self.state = "running"

    async def _publish(self, body: BodyStoreHandle, judge: InspectionHandle):
        next_snapshot = monotonic()
        while True:
            try:
                judge.check_health()
                rows = await _retry_ipc(body.verdicts, 100)
                coverage = None
                if monotonic() >= next_snapshot:
                    coverage = await _retry_ipc(body.diagnostics)
                    if self.capture is not None:
                        coverage.update(self.capture.counters)
                    next_snapshot = monotonic() + 5
            except Exception:
                self._sidecar_failed()
                await self.sink.try_write_inspection_state({"status": self.state})
                break
            if coverage is not None:
                await self.sink.try_write_inspection_state({"status": self.state, "coverage": coverage})
            if rows:
                committed = await self.sink.commit_inspections(self.run_id, rows)
                if committed:
                    try:
                        await _retry_ipc(body.acknowledge, committed)
                    except Exception:
                        self.state = "acknowledgement_failed"
                        await self.sink.try_write_inspection_state({"status": self.state})
                        break
            await asyncio.sleep(0.1)

    async def _drain(self, body: BodyStoreHandle):
        if self.capture is not None:
            # A zero Judge budget still allows accepted answers to reach disk.
            async with asyncio.timeout(15):
                await self.capture.queue.join()
        async with asyncio.timeout(self.drain_seconds):
            await body.stop_intake()
            if self.pump is not None:
                while not self.pump.done() and await body.pending():
                    await asyncio.sleep(0.05)

    async def _finish_intake(self, body: BodyStoreHandle, cancellation: CancellationToken | None, partial: bool):
        if not partial:
            if cancellation is None:
                return await self._drain(body)
            if not cancellation.is_cancelled():
                drain = asyncio.create_task(self._drain(body))
                stopped = asyncio.create_task(cancellation.wait())
                try:
                    done, _ = await asyncio.wait((drain, stopped), return_when=asyncio.FIRST_COMPLETED)
                    if drain in done:
                        return await drain
                finally:
                    drain.cancel()
                    stopped.cancel()
                    await asyncio.gather(drain, stopped, return_exceptions=True)
        if self.state == "running":
            self.state = "interrupted"
        if self.capture is not None:
            async with asyncio.timeout(1):
                await self.capture.queue.join()
        async with asyncio.timeout(0.5):
            await body.stop_intake()

    async def close(self, *, cancellation: CancellationToken | None = None, partial: bool = False):
        if self.body is None:
            await self.sink.write_run_measurement("response_inspector_state", {"status": self.state})
            return
        coverage = {}
        try:
            try:
                await self._finish_intake(self.body, cancellation, partial)
            except TimeoutError:
                if self.state == "running":
                    self.state = "drain_timeout"
            except Exception:
                self._sidecar_failed()
            finally:
                if self.capture is not None:
                    await self.capture.close()
            if self.pump is not None:
                self.pump.cancel()
                with suppress(asyncio.CancelledError):
                    await self.pump
            try:
                async with asyncio.timeout(1):
                    coverage = await self.body.diagnostics()
            except Exception:
                self._sidecar_failed()
        finally:
            try:
                await self.resources.aclose()
            except Exception:
                self._sidecar_failed()
                logger.warning("response inspector sidecar exited abnormally run_id=%s", self.run_id)
        if self.capture is not None:
            coverage.update(self.capture.counters)
        await self.sink.write_run_measurement("response_inspector_state", {
            "status": "finished" if self.state == "running" else self.state,
            "coverage": coverage,
        })
