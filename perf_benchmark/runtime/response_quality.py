"""Nonblocking native-handle handoff to an independently owned checker process."""
import asyncio
from dataclasses import dataclass, field
from contextlib import suppress
from datetime import datetime
import multiprocessing
from multiprocessing.connection import wait
import fcntl
import os
from pathlib import Path
import queue
import shutil
import threading
import time

from perf_benchmark.core.launch_environment import credential_override
from perf_benchmark.pipeline.contracts.response_quality import QualityIdentity
from perf_benchmark.pipeline.resources import finish_task
from perf_benchmark.runtime.response_quality_process import error_facts, process_main


_SHUTDOWN_TIMEOUT_SECONDS = 2.0


@dataclass
class _Job:
    identity: QualityIdentity
    handle: object
    complete: bool
    reason: str | None
    captured: float
    receipts: dict = field(default_factory=dict)
    acknowledged: bool = False


class ResponseQualityRuntime:
    @classmethod
    async def create(cls, settings, run_id, sink):
        if not settings.enabled:
            raise ValueError("response quality is disabled")
        self = cls(settings, run_id, sink)
        startup = asyncio.create_task(asyncio.to_thread(self._start))
        ready = False
        try:
            # finish_task joins the owning startup thread through repeated cancels.
            await finish_task(startup)
            await self._publish()
            ready = True
        finally:
            if not ready:
                # finish_task re-raises cancellation only after joining startup;
                # finally still transfers ownership through completed cleanup.
                await finish_task(asyncio.create_task(asyncio.to_thread(self._close, True)))
        self._monitor_task = asyncio.create_task(self._monitor(), name="quality-state")
        return self

    def __init__(self, settings, run_id, sink):
        from perf_benchmark import _native
        self.settings, self.run_id, self.sink = settings, run_id, sink
        self._checkers = settings.checkers()
        # The native owner thread is the request loop, so initialization stays here.
        self.native_budget = _native.QualityBudget(settings.memory_bytes, settings.max_response_bytes)
        self._lock = threading.RLock()
        self._jobs = {}
        self._receipts = set()
        self._out = queue.Queue(settings.pending_responses)
        self._acks = queue.Queue(settings.pending_responses)
        self._stop = threading.Event()
        self._changed = threading.Event()
        self._phase = "collecting"
        self._serial = 0
        self._captured = 0
        self._started_ns = time.monotonic_ns()
        self._finished_ns = None
        self._failure = None
        self._errors = 0
        self._bytes = self._files = 0
        self._pending_high_water = self._spool_bytes_high_water = 0
        self._active = self._copy_high_water = self._started_jobs = 0
        self._queue_wait_total = self._queue_wait_max = 0
        self._cleanup_pending = False
        self._directory = None
        self._owner = None
        self._sender = self._receiver = None
        self._sender_done = threading.Event()
        self._receiver_done = threading.Event()
        self._cleanup_done = threading.Event()
        self._cleanup_done.set()
        self._spool_removed = False
        self._late_cleanup_pending = False

    def _start(self):
        context = multiprocessing.get_context("spawn")
        self._connection, child = context.Pipe()
        args = (child, self.settings)
        name = self.settings.judge.api_key_env
        if name and (key := credential_override(name)) is not None:
            args += ({name: key},)
        self._process = context.Process(target=process_main, args=args,
                                        name="response-quality", daemon=True)
        try:
            self._process.start()
            child.close()
            if not self._connection.poll(10):
                raise OSError("quality startup deadline")
            message = self._connection.recv()
            self._directory = Path(message[1])
            self._owner = os.open(self._directory / "owner.lock", os.O_RDWR | os.O_NOFOLLOW)
            fcntl.flock(self._owner, fcntl.LOCK_SH)
            self._sender = threading.Thread(target=self._send, name="quality-sender", daemon=True)
            self._receiver = threading.Thread(target=self._receive, name="quality-receiver", daemon=True)
            self._sender.start()
            self._receiver.start()
        except Exception:
            child.close()
            stopped = self._stop_worker()
            try:
                if not stopped:
                    raise RuntimeError("quality resource shutdown deadline exceeded")
                self._remove_spool()
            except OSError:
                self._cleanup_pending = True
                raise
            finally:
                self._release_owner_if_idle()

    def _stop_worker(self):
        deadline = time.monotonic() + _SHUTDOWN_TIMEOUT_SECONDS
        self._stop.set()
        if self._process.is_alive():
            self._process.terminate()
        if self._process.pid is not None:
            self._process.join(max(0, (deadline - time.monotonic()) / 2))
            if self._process.is_alive():
                self._process.kill()
                self._process.join(max(0, deadline - time.monotonic()))
        for thread in (self._sender, self._receiver):
            # Thread.start can fail after the other thread was already started.
            if thread is not None and thread.ident is not None:
                thread.join(max(0, deadline - time.monotonic()))
        stopped = not self._process.is_alive() and all(
            thread is None or not thread.is_alive() for thread in (self._sender, self._receiver))
        if stopped:
            self._connection.close()
            self._active = 0
        else:
            self._cleanup_pending = True
        return stopped

    def _release_owner_if_idle(self, *, worker_exited=False):
        with self._lock:
            if (self._late_cleanup_pending or (not worker_exited and self._process.is_alive())
                    or not self._cleanup_done.is_set() or any(
                    thread is not None and thread.ident is not None and not done.is_set()
                    for thread, done in ((self._sender, self._sender_done),
                                         (self._receiver, self._receiver_done)))):
                return
            if self._owner is not None:
                os.close(self._owner)
                self._owner = None
            self._connection.close()
            self._active = 0
            if self._spool_removed:
                self._jobs.clear()
                self._bytes = self._files = 0
                self._cleanup_pending = False

    def _finish_late_cleanup(self, remove_spool):
        worker_exited = False
        try:
            if self._process.pid is not None:
                wait((self._process.sentinel,))
                worker_exited = True
                self._process.join()
            for thread in (self._sender, self._receiver):
                if thread is not None and thread.ident is not None:
                    thread.join()
            self._cleanup_done.wait()
            if remove_spool:
                self._remove_spool()
        except BaseException as error:
            with self._lock:
                self._failure = self._failure or error
                self._cleanup_pending = True
        finally:
            with self._lock:
                self._late_cleanup_pending = False
            # The sentinel is authoritative even during another thread's waitpid.
            self._release_owner_if_idle(worker_exited=worker_exited)

    def _remove_spool(self):
        if self._directory is None:
            return
        errors = []
        self._cleanup_done.clear()
        def remove():
            try:
                shutil.rmtree(self._directory)
            except FileNotFoundError:
                pass
            except BaseException as error:
                errors.append(error)
            finally:
                self._spool_removed = not errors
                self._cleanup_done.set()
                if self._phase == "finished":
                    self._release_owner_if_idle()
        cleanup = threading.Thread(target=remove, name="quality-cleanup", daemon=True)
        try:
            cleanup.start()
        except BaseException:
            self._cleanup_done.set()
            raise
        cleanup.join(_SHUTDOWN_TIMEOUT_SECONDS)
        if not self._cleanup_done.is_set():
            raise RuntimeError("quality spool cleanup deadline exceeded")
        if errors:
            raise errors[0]

    def _submit(self, facts):
        receipts = []
        for fact in facts:
            receipt = self.sink.write_quality(fact)
            with self._lock:
                self._receipts.add(receipt)
            def completed(future):
                with self._lock:
                    self._receipts.discard(future)
                    if future.exception() is not None:
                        self._failure = future.exception()
                self._changed.set()
            receipt.add_done_callback(completed)
            receipts.append(receipt)
        return tuple(receipts)

    def offer(self, trial_id, session_id, turn_id, attempt_no, *, handle, complete, reason,
              finish_reason=None, output_kind=None):
        identity = QualityIdentity(self.run_id, trial_id, session_id, turn_id, attempt_no)
        with self._lock:
            self._captured += 1
            rejection = None
            if self._failure is not None:
                if handle is not None:
                    handle.release()
                raise self._failure
            if self._phase != "collecting" or self._stop.is_set() or not self._process.is_alive():
                rejection = "worker_exited"
            elif handle is None:
                rejection = reason or "no_text"
            elif len(self._jobs) >= self.settings.pending_responses:
                rejection = "queue_full"
            if rejection:
                if handle is not None:
                    handle.release()
                self._errors += rejection not in {"no_text", "non_text_output"}
                self._submit(error_facts(identity, self._checkers, rejection))
                return
            self._serial += 1
            job = self._serial
            self._jobs[job] = _Job(identity, handle, complete, reason, time.monotonic())
            self._pending_high_water = max(self._pending_high_water, len(self._jobs))
            self._out.put_nowait(job)

    def _send(self):
        try:
            while not self._stop.is_set():
                try:
                    job = self._acks.get_nowait()
                except queue.Empty:
                    job = None
                if job is not None:
                    self._connection.send(("ack", job))
                    continue
                try:
                    job = self._out.get(timeout=.02)
                except queue.Empty:
                    continue
                with self._lock:
                    item = self._jobs.get(job)
                if item is None:
                    continue
                handle = item.handle
                try:
                    self._connection.send(("body", job, item.identity, handle.byte_count,
                                           item.complete, item.reason, item.captured))
                    while chunk := handle.read_chunk(65536):
                        self._connection.send_bytes(chunk)
                    self._connection.send_bytes(b"")
                finally:
                    handle.release()
                    item.handle = None
        except Exception:
            self._stop.set()
            self._changed.set()
        finally:
            while True:
                try:
                    job = self._out.get_nowait()
                except queue.Empty:
                    break
                with self._lock:
                    item = self._jobs.get(job)
                    if item is not None and item.handle is not None:
                        item.handle.release()
                        item.handle = None
            self._sender_done.set()
            if self._phase == "finished":
                self._release_owner_if_idle()

    def _acknowledge(self, job):
        # At most two checker receipts. The writer callback queues a tiny ACK;
        # it never waits for IPC, and offer never contends with an O(pending) scan.
        with self._lock:
            item = self._jobs.get(job)
            if (item is not None and not item.acknowledged
                    and len(item.receipts) == len(self._checkers) and all(
                        receipt.done() and receipt.exception() is None for receipt in item.receipts.values())):
                self._acks.put_nowait(job)
                item.acknowledged = True
        self._changed.set()

    def _receive(self):
        try:
            # Drain already delivered checker facts even after stop/terminate.
            # Only EOF or a dead worker with an empty pipe ends reception.
            while True:
                if self._connection.poll(.02):
                    message = self._connection.recv()
                    kind, job, *values = message
                    with self._lock:
                        item = self._jobs.get(job)
                        if kind == "result" and item is not None:
                            for fact in values[0]:
                                if fact.checker_id in item.receipts:
                                    continue
                                receipt, = self._submit((fact,))
                                item.receipts[fact.checker_id] = receipt
                                receipt.add_done_callback(lambda _, job=job: self._acknowledge(job))
                                self._errors += fact.status == "error"
                        elif kind == "started":
                            self._active += 1
                            self._started_jobs += 1
                            self._queue_wait_total += values[0]
                            self._queue_wait_max = max(self._queue_wait_max, values[0])
                            self._copy_high_water = max(self._copy_high_water,
                                                       self._active * self.settings.worker_slot_bytes)
                        elif kind == "checked":
                            self._active -= 1
                        elif kind == "spooled":
                            self._bytes, self._files = values
                            self._spool_bytes_high_water = max(self._spool_bytes_high_water, self._bytes)
                        elif kind == "deleted":
                            self._jobs.pop(job, None)
                            self._bytes, self._files = values
                        elif kind == "delete_failed":
                            self._cleanup_pending = True
                            self._errors += 1
                            self._stop.set()
                    self._changed.set()
                if not self._process.is_alive() and not self._connection.poll():
                    break
        except (EOFError, BrokenPipeError, OSError):
            pass
        except BaseException as error:
            self._failure = error
        finally:
            self._receiver_done.set()
            if self._phase == "finished":
                # EOF can precede waitpid observing exit. Give late termination
                # one bounded reap opportunity; an unkillable owner stays owned.
                if self._process.is_alive():
                    self._process.join(_SHUTDOWN_TIMEOUT_SECONDS)
                self._release_owner_if_idle()
            self._changed.set()

    def diagnostics(self):
        with self._lock:
            return dict(phase=self._phase, pending=len(self._jobs), spool_bytes=self._bytes,
                        spool_files=self._files, errors=self._errors, cleanup_pending=self._cleanup_pending,
                        captured=self._captured, started_ns=self._started_ns, finished_ns=self._finished_ns,
                        pending_high_water=self._pending_high_water, spool_bytes_high_water=self._spool_bytes_high_water,
                        active_checkers=self._active, started_jobs=self._started_jobs,
                        queue_wait_ns_total=self._queue_wait_total, queue_wait_ns_max=self._queue_wait_max,
                        worker_pid=self._process.pid, worker_slot_bytes=self.settings.worker_slot_bytes,
                        worker_copy_budget_bytes=self.settings.worker_memory_bytes,
                        worker_slots=min(self.settings.worker_concurrency,
                                         self.settings.worker_memory_bytes // self.settings.worker_slot_bytes),
                        worker_copy_reserved_bytes=self._active * self.settings.worker_slot_bytes,
                        worker_copy_high_water_bytes=self._copy_high_water)

    async def _publish(self):
        await self.sink.write_run_measurement("response_quality_state", self.diagnostics())

    async def _monitor(self):
        try:
            while True:
                await asyncio.sleep(1)
                await self._publish()
        except asyncio.CancelledError:
            pass
        except BaseException as error:
            self._failure = error
            self._changed.set()

    async def close(self, cancelled=False, *, finished_at=None):
        # Cancellation at state publication must not strand owned processes.
        await finish_task(asyncio.create_task(self._close_async(cancelled, finished_at)))

    async def _close_async(self, cancelled, finished_at):
        if self._phase != "finished":
            self._phase = "draining"
            try:
                await self._publish()
            except Exception as error:
                self._failure = error
        self._monitor_task.cancel()
        with suppress(asyncio.CancelledError):
            await self._monitor_task
        work = asyncio.create_task(asyncio.to_thread(self._close, cancelled, finished_at))
        try:
            await finish_task(work)
        finally:
            await self._publish()

    def _close(self, cancelled, finished_at=None):
        if self._phase == "finished":
            if self._failure is not None:
                raise self._failure
            return
        self._phase = "draining"
        deadline = time.monotonic() + self.settings.drain_timeout_seconds
        if finished_at is not None:
            # Run end precedes Metrics cleanup. Do not restart the seven-day
            # detail retention clock here; leave one second before its boundary.
            remaining = datetime.fromisoformat(finished_at).timestamp() + 7 * 86400 - 1 - time.time()
            deadline = min(deadline, time.monotonic() + max(0, remaining))
        reason = "cancelled" if cancelled else "drain_timeout"
        while not cancelled and self._process.is_alive() and not self._stop.is_set():
            with self._lock:
                pending = bool(self._jobs)
                failure = self._failure
            if not pending or failure is not None or time.monotonic() >= deadline:
                break
            self._changed.wait(min(.05, max(0, deadline - time.monotonic())))
            self._changed.clear()
        if not self._process.is_alive():
            reason = "worker_exited"
        # Closing the child endpoint also releases a blocked body/ACK sender.
        stopped = self._stop_worker()
        remove_spool = False
        try:
            with self._lock:
                for item in self._jobs.values():
                    if item.handle is not None and stopped:
                        item.handle.release()
                        item.handle = None
                    if self._failure is None:
                        missing = tuple(checker for checker in self._checkers
                                        if checker["checker_id"] not in item.receipts)
                        facts = error_facts(item.identity, missing, reason)
                        item.receipts.update((fact.checker_id, receipt)
                                             for fact, receipt in zip(facts, self._submit(facts)))
                        self._errors += len(facts)
            # Formal commit reliability can outlast the checker-work deadline.
            # There is no per-response global flush and no overwrite of verdicts.
            for item in self._jobs.values():
                for receipt in item.receipts.values():
                    receipt.result()
            with self._lock:
                outstanding = tuple(self._receipts)
            for receipt in outstanding:
                receipt.result()
            if self._failure is not None:
                raise self._failure
            remove_spool = True
            if not stopped:
                raise RuntimeError("quality resource shutdown deadline exceeded")
            self._remove_spool()
            self._jobs.clear()
            self._bytes = self._files = 0
            self._cleanup_pending = False
        except BaseException as error:
            self._failure = error
            self._cleanup_pending = self._directory is not None or not stopped
            raise
        finally:
            with self._lock:
                # Register deferred ownership before transfer callbacks see finished.
                self._late_cleanup_pending = not stopped
                self._finished_ns = time.monotonic_ns()
                self._phase = "finished"
            if not stopped:
                try:
                    threading.Thread(target=self._finish_late_cleanup, args=(remove_spool,),
                                     name="quality-late-cleanup", daemon=True).start()
                except BaseException:
                    with self._lock:
                        self._late_cleanup_pending = False
                    self._release_owner_if_idle()
                    raise
            self._release_owner_if_idle()
