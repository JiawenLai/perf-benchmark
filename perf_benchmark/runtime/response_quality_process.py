"""Child ingestion owns spool files; bounded checker threads own decoded payloads."""
from concurrent.futures import ThreadPoolExecutor
import os
import threading
import time

from perf_benchmark.core.launch_environment import launch_environment
from perf_benchmark.pipeline.contracts.response_quality import ResponseQualityFact
from perf_benchmark.runtime.response_quality_rules import check_rules
from perf_benchmark.runtime.response_quality_spool import Spool


def error_facts(identity, checkers, reason):
    now = time.monotonic_ns()
    status = "not_applicable" if reason in {"no_text", "non_text_output"} else "error"
    return tuple(ResponseQualityFact(identity=identity, **checker, status=status, complete=False,
                 input_chars=0, checked_chars=0, reason_codes=(reason,), started_ns=now,
                 finished_ns=now) for checker in checkers)


def _check(settings, identity, path, complete, reason, captured):
    checkers = settings.checkers()
    if time.monotonic() - captured > settings.queue_timeout_seconds:
        yield from error_facts(identity, checkers, "queue_timeout")
        return
    try:
        text = path.read_bytes().decode("utf-8", errors="replace")
    except OSError:
        yield from error_facts(identity, checkers, "spool_write_failed")
        return
    for checker in checkers:
        started = time.monotonic_ns()
        score = None
        try:
            if checker["checker_id"] == "rules":
                status, reasons = check_rules(text, settings.rules)
            else:
                from perf_benchmark.integrations.response_quality_judge import judge_answer
                status, reasons, score = judge_answer(text, settings.judge)
        except Exception:
            status, reasons = "error", ("execution_error",)
        full = complete and status not in {"error", "not_applicable"}
        if not complete and status == "pass":
            status = "inconclusive"
        if not complete:
            reasons = tuple(set(reasons) | {reason or "partial_response"})
        yield ResponseQualityFact(identity=identity, **checker, status=status, complete=full,
                     input_chars=len(text), checked_chars=0 if status == "error" else len(text),
                     reason_codes=reasons, started_ns=started, finished_ns=time.monotonic_ns(), score=score)


def process_main(connection, settings, credentials=None):
    """EOF is parent death: no recovery, and checker threads die with this process."""
    spool = None
    send_lock = threading.Lock()
    def send(message):
        with send_lock:
            connection.send(message)
    try:
        spool = Spool(settings)
        slots = min(settings.worker_concurrency,
                    settings.worker_memory_bytes // settings.worker_slot_bytes)
        executor = ThreadPoolExecutor(max_workers=slots, thread_name_prefix="quality-check")
        send(("ready", str(spool.directory)))
        def check(job, identity, path, complete, reason, captured):
            send(("started", job, max(0, time.monotonic_ns() - int(captured * 1e9))))
            try:
                with launch_environment(credentials):
                    for fact in _check(settings, identity, path, complete, reason, captured):
                        send(("result", job, (fact,)))
            except (BrokenPipeError, EOFError, OSError):
                pass
            except Exception:
                send(("result", job, error_facts(identity, settings.checkers(), "execution_error")))
            finally:
                send(("checked", job))
        while True:
            command = connection.recv()
            if command[0] == "stop":
                break
            if command[0] == "ack":
                job = command[1]
                try:
                    if job in spool.files:
                        spool.delete(job)
                    send(("deleted", job, spool.bytes, len(spool.files)))
                except OSError:
                    send(("delete_failed", job))
                continue
            _, job, identity, size, complete, reason, captured = command
            failure = None
            try:
                path = spool.reserve(job, size)
                if path is None:
                    failure = "disk_budget_exhausted"
                stream = path.open("xb") if path is not None else None
            except OSError:
                stream = None
                failure = "spool_write_failed"
            received = 0
            try:
                while chunk := connection.recv_bytes(65536):
                    received += len(chunk)
                    if stream is not None and failure is None:
                        try:
                            stream.write(chunk)
                        except OSError:
                            failure = "spool_write_failed"
            finally:
                if stream is not None:
                    try:
                        stream.close()
                    except OSError:
                        failure = "spool_write_failed"
            if received != size:
                failure = "response_incomplete"
            if failure is None:
                try:
                    path = spool.ready(job)
                except OSError:
                    failure = "spool_write_failed"
            send(("spooled", job, spool.bytes, len(spool.files)))
            if failure:
                send(("result", job, error_facts(identity, settings.checkers(), failure)))
            else:
                executor.submit(check, job, identity, path, complete, reason, captured)
    except (EOFError, BrokenPipeError, OSError):
        pass
    finally:
        if spool is not None:
            try:
                spool.close()
            except OSError:
                pass
        connection.close()
        # A dead parent must not keep an HTTP request/thread alive until its timeout.
        os._exit(0)
