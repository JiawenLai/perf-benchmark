"""Real helper processes, observable files, and explicit durable commit receipts."""
import asyncio
from concurrent.futures import Future
import json
from pathlib import Path
import threading

import pytest

from perf_benchmark.core.response_quality import QualitySettings


def settings(tmp_path, **overrides):
    return QualitySettings.parse(dict(
        enabled=True, judge={"enabled": False}, max_response_bytes=4096,
        memory_bytes=16384, spool_bytes=16384, spool_files=4, pending_responses=4,
        worker_memory_bytes=393216, worker_concurrency=2, queue_timeout_seconds=5,
        drain_timeout_seconds=5, spool_directory=str(tmp_path),
    ) | overrides)


class Body:
    def __init__(self, text):
        self.data = text.encode()
        self.byte_count = len(self.data)
        self.released = False
        self.creator = threading.get_ident()

    def read_chunk(self, size):
        assert threading.get_ident() != self.creator
        assert size <= 65536
        chunk, self.data = self.data[:size], self.data[size:]
        return chunk

    def release(self):
        self.released = True
        self.data = b""


class Sink:
    def __init__(self, delayed=False):
        self.facts = []
        self.receipts = []
        self.delayed = delayed
        self.measurements = []

    async def write_run_measurement(self, name, value):
        self.measurements.append((name, value))

    def write_quality(self, fact):
        receipt = Future()
        self.facts.append(fact)
        self.receipts.append(receipt)
        if not self.delayed:
            receipt.set_result(None)
        return receipt


async def until(predicate, timeout=5):
    async with asyncio.timeout(timeout):
        while not predicate():
            await asyncio.sleep(.01)


def _worker_with_controlled_late_exit(connection, config, *, pipe_close, exit_release):
    from perf_benchmark.runtime.response_quality_spool import Spool
    spool = Spool(config)
    (spool.directory / "captured.ready").write_bytes(b"private captured answer")
    connection.send(("ready", str(spool.directory)))
    if not pipe_close.wait(10):
        raise RuntimeError("test pipe-close gate timed out")
    connection.close()
    if not exit_release.wait(10):
        raise RuntimeError("test process-exit gate timed out")
    # Simulate a child that exits without removing its private spool.


def test_fixed_rules_corpus():
    from perf_benchmark.runtime.response_quality_rules import check_rules
    fixture = Path(__file__).parents[1] / "fixtures/response_quality/rules.json"
    config = settings(Path("/tmp"))
    for case in json.loads(fixture.read_text()):
        status, reasons = check_rules(case["text"], config.rules)
        assert (status, list(reasons)) == (case["status"], case["reasons"]), case["name"]


@pytest.mark.asyncio
async def test_body_survives_until_durable_receipt_then_deleted(tmp_path):
    from perf_benchmark.runtime.response_quality import ResponseQualityRuntime
    sink = Sink(delayed=True)
    runtime = await ResponseQualityRuntime.create(settings(tmp_path), "run", sink)
    body = Body("这是一个正常回答。")
    runtime.offer("trial", "session", "turn", 1, handle=body, complete=True, reason=None)
    await until(lambda: len(sink.facts) == 1)
    assert body.released
    assert sink.facts[0].status == "pass"
    assert list(tmp_path.rglob("*.ready"))
    assert runtime.diagnostics()["pending"] == 1
    sink.receipts[0].set_result(None)
    await runtime.close()
    assert not list(tmp_path.rglob("*.ready"))
    assert not list(tmp_path.rglob("*.part"))
    assert runtime.diagnostics()["phase"] == "finished"
    assert runtime.diagnostics()["pending"] == 0


@pytest.mark.asyncio
async def test_progress_is_published_through_sink_with_no_raw_paths(tmp_path):
    from perf_benchmark.runtime.response_quality import ResponseQualityRuntime
    sink = Sink()
    runtime = await ResponseQualityRuntime.create(settings(tmp_path), "run", sink)
    runtime.offer("trial", "session", "turn", 1, handle=None, complete=False, reason="no_text")
    await runtime.close()
    states = [value for name, value in sink.measurements if name == "response_quality_state"]
    assert {state["phase"] for state in states} == {"collecting", "draining", "finished"}
    assert states[-1]["captured"] == 1
    assert states[-1]["finished_ns"] >= states[-1]["started_ns"] > 0
    assert str(tmp_path) not in json.dumps(states)


@pytest.mark.asyncio
async def test_partial_and_nontext_never_claim_full_pass(tmp_path):
    from perf_benchmark.runtime.response_quality import ResponseQualityRuntime
    sink = Sink()
    runtime = await ResponseQualityRuntime.create(settings(tmp_path), "run", sink)
    runtime.offer("trial", "session", "partial", 1, handle=Body("normal answer"), complete=False, reason="response_incomplete")
    runtime.offer("trial", "session", "image", 1, handle=None, complete=False, reason="non_text_output")
    await runtime.close()
    facts = {fact.identity.turn_id: fact for fact in sink.facts}
    assert facts["partial"].status == "inconclusive"
    assert facts["partial"].checked_chars == 13
    assert facts["image"].status == "not_applicable"
    assert all(not fact.complete for fact in facts.values())


@pytest.mark.asyncio
async def test_receiver_accepts_multiple_verdicts_before_any_commit(tmp_path):
    from perf_benchmark.runtime.response_quality import ResponseQualityRuntime
    sink = Sink(delayed=True)
    runtime = await ResponseQualityRuntime.create(settings(tmp_path), "run", sink)
    for number in range(4):
        runtime.offer("trial", "session", str(number), 1, handle=Body("a different normal answer"), complete=True, reason=None)
    await until(lambda: len(sink.facts) == 4)
    assert len(list(tmp_path.rglob("*.ready"))) == 4
    for receipt in sink.receipts:
        receipt.set_result(None)
    await runtime.close()
    assert runtime.diagnostics()["pending"] == 0


@pytest.mark.asyncio
async def test_pending_and_disk_budget_rejections_preserve_load_and_facts(tmp_path):
    from perf_benchmark.runtime.response_quality import ResponseQualityRuntime
    sink = Sink(delayed=True)
    runtime = await ResponseQualityRuntime.create(settings(tmp_path, pending_responses=2, spool_files=1), "run", sink)
    bodies = [Body("normal") for _ in range(3)]
    for number, body in enumerate(bodies):
        runtime.offer("trial", "session", str(number), 1, handle=body, complete=True, reason=None)
    await until(lambda: len(sink.facts) == 3)
    assert sorted(fact.status for fact in sink.facts) == ["error", "error", "pass"]
    assert {reason for fact in sink.facts for reason in fact.reason_codes} == {"queue_full", "disk_budget_exhausted"}
    assert all(body.released for body in bodies)
    assert len(list(tmp_path.rglob("*.ready"))) == 1
    for receipt in sink.receipts:
        receipt.set_result(None)
    await runtime.close()


@pytest.mark.asyncio
async def test_child_death_and_subsequent_offer_record_errors_without_hanging(tmp_path):
    from perf_benchmark.runtime.response_quality import ResponseQualityRuntime
    sink = Sink()
    runtime = await ResponseQualityRuntime.create(settings(tmp_path), "run", sink)
    runtime._process.kill()
    await asyncio.to_thread(runtime._process.join)
    body = Body("normal")
    runtime.offer("trial", "session", "after", 1, handle=body, complete=True, reason=None)
    await runtime.close()
    assert body.released
    assert sink.facts[0].reason_codes == ("worker_exited",)
    assert not list(tmp_path.rglob("*.ready"))


@pytest.mark.asyncio
async def test_failed_formal_receipt_retains_unacknowledged_spool(tmp_path):
    from perf_benchmark.runtime.response_quality import ResponseQualityRuntime
    sink = Sink(delayed=True)
    runtime = await ResponseQualityRuntime.create(settings(tmp_path), "run", sink)
    runtime.offer("trial", "session", "turn", 1, handle=Body("normal"), complete=True, reason=None)
    await until(lambda: len(sink.facts) == 1)
    sink.receipts[0].set_exception(RuntimeError("formal writer failed"))
    with pytest.raises(RuntimeError, match="formal writer failed"):
        await runtime.close()
    assert list(tmp_path.rglob("*.ready"))
    assert runtime.diagnostics()["cleanup_pending"] is True
    # A new startup removes the unlocked orphan, without replaying any body.
    next_sink = Sink()
    next_runtime = await ResponseQualityRuntime.create(settings(tmp_path), "next", next_sink)
    assert not list(tmp_path.rglob("*.ready"))
    assert not next_sink.facts
    await next_runtime.close()


@pytest.mark.asyncio
async def test_startup_does_not_remove_another_live_workers_spool(tmp_path):
    from perf_benchmark.runtime.response_quality import ResponseQualityRuntime
    sink = Sink(delayed=True)
    runtime = await ResponseQualityRuntime.create(settings(tmp_path), "run", sink)
    runtime.offer("trial", "session", "turn", 1, handle=Body("normal"), complete=True, reason=None)
    await until(lambda: len(sink.facts) == 1)
    body_paths = list(tmp_path.rglob("*.ready"))
    foreign = tmp_path / "user-data"
    foreign.mkdir()
    (foreign / "keep").write_text("unrelated")
    second = await ResponseQualityRuntime.create(settings(tmp_path), "second", Sink())
    assert all(path.exists() for path in body_paths)
    assert (foreign / "keep").read_text() == "unrelated"
    await second.close()
    sink.receipts[0].set_result(None)
    await runtime.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("cancelled", [True, False])
async def test_cancel_or_deadline_stops_http_and_accounts_each_checker(tmp_path, cancelled):
    from aiohttp import web
    from aiohttp.test_utils import TestServer
    from perf_benchmark.runtime.response_quality import ResponseQualityRuntime
    started = asyncio.Event()
    release = asyncio.Event()
    async def respond(_):
        started.set()
        await release.wait()
        return web.json_response({})
    app = web.Application()
    app.router.add_post("/judge", respond)
    async with TestServer(app) as server:
        sink = Sink()
        config = settings(tmp_path, drain_timeout_seconds=.05, judge=dict(
            endpoint=str(server.make_url("/judge")), model="test", timeout_seconds=20))
        runtime = await ResponseQualityRuntime.create(config, "run", sink)
        runtime.offer("trial", "session", "turn", 1, handle=Body("normal"), complete=True, reason=None)
        await asyncio.wait_for(started.wait(), 5)
        try:
            await asyncio.wait_for(runtime.close(cancelled=cancelled), 2)
        finally:
            release.set()
    assert len(sink.facts) == 2
    results = {fact.checker_id: fact for fact in sink.facts}
    assert results["rules"].status == "pass"
    assert results["judge"].reason_codes == (("cancelled",) if cancelled else ("drain_timeout",))
    assert not runtime._process.is_alive()
    assert not list(tmp_path.rglob("*.ready"))


@pytest.mark.asyncio
async def test_deadline_waits_for_existing_verdict_receipt_without_rewriting(tmp_path):
    from perf_benchmark.runtime.response_quality import ResponseQualityRuntime
    sink = Sink(delayed=True)
    runtime = await ResponseQualityRuntime.create(settings(tmp_path, drain_timeout_seconds=.05), "run", sink)
    runtime.offer("trial", "session", "turn", 1, handle=Body("normal"), complete=True, reason=None)
    await until(lambda: len(sink.facts) == 1)
    closing = asyncio.create_task(runtime.close())
    await asyncio.sleep(.1)
    assert not closing.done()
    assert len(sink.facts) == 1 and sink.facts[0].status == "pass"
    assert list(tmp_path.rglob("*.ready"))
    sink.receipts[0].set_result(None)
    await closing
    assert not list(tmp_path.rglob("*.ready"))


@pytest.mark.asyncio
async def test_queue_deadline_is_capture_based_and_checkers_are_independent(tmp_path):
    from aiohttp import web
    from aiohttp.test_utils import TestServer
    from perf_benchmark.runtime.response_quality import ResponseQualityRuntime
    started = asyncio.Event()
    release = asyncio.Event()
    async def respond(_):
        started.set()
        await release.wait()
        return web.json_response({"choices": [{"message": {"content": json.dumps(
            {"status": "fail", "reason_codes": ["incoherent"], "score": .1})}}]})
    app = web.Application()
    app.router.add_post("/judge", respond)
    async with TestServer(app) as server:
        sink = Sink()
        config = settings(tmp_path, queue_timeout_seconds=.1, judge=dict(
            endpoint=str(server.make_url("/judge")), model="test", timeout_seconds=5))
        runtime = await ResponseQualityRuntime.create(config, "run", sink)
        runtime.offer("trial", "session", "first", 1, handle=Body("normal"), complete=True, reason=None)
        await asyncio.wait_for(started.wait(), 5)
        runtime.offer("trial", "session", "queued", 1, handle=Body("normal"), complete=True, reason=None)
        await asyncio.sleep(.15)
        release.set()
        await runtime.close()
    results = {(fact.identity.turn_id, fact.checker_id): fact for fact in sink.facts}
    assert results["first", "rules"].status == "pass"
    assert results["first", "judge"].status == "fail"
    assert results["queued", "rules"].reason_codes == ("queue_timeout",)
    assert results["queued", "judge"].reason_codes == ("queue_timeout",)


@pytest.mark.asyncio
async def test_native_memory_rejection_is_recorded_and_sender_releases_reservation(tmp_path):
    from aiohttp import web
    from aiohttp.test_utils import TestServer
    from perf_benchmark import _native
    from perf_benchmark.runtime.response_quality import ResponseQualityRuntime
    from tests.runtime.native_support import request
    async def respond(_):
        return web.json_response({"choices": [{"index": 0, "message": {"content": "native answer"}}]})
    app = web.Application()
    app.router.add_post("/", respond)
    sink = Sink()
    runtime = await ResponseQualityRuntime.create(settings(tmp_path, memory_bytes=4096), "run", sink)
    async with TestServer(app) as server:
        trial = _native.create_trial("openai-chat", quality_budget=runtime.native_budget)
        try:
            value = {"url": str(server.make_url("/")), "stream": False}
            first = await request(trial, value)
            second = await request(trial, value)
            assert second.quality_reason == "memory_budget_exhausted"
            for turn, result in (("first", first), ("second", second)):
                runtime.offer("trial", "session", turn, 1, handle=result.quality_body,
                              complete=result.quality_complete, reason=result.quality_reason)
            await until(lambda: len(sink.facts) == 2)
            third = await request(trial, value)
            assert third.quality_body is not None
            runtime.offer("trial", "session", "third", 1, handle=third.quality_body,
                          complete=third.quality_complete, reason=third.quality_reason)
        finally:
            await trial.close()
    await runtime.close()
    assert sorted(fact.status for fact in sink.facts) == ["error", "pass", "pass"]
    assert not list(tmp_path.rglob("*.ready"))


@pytest.mark.asyncio
async def test_parent_process_death_cleans_child_owned_spool(tmp_path):
    import sys
    script = '''
import asyncio, os
from tests.runtime.test_response_quality_worker import settings, Sink, Body, until
from perf_benchmark.runtime.response_quality import ResponseQualityRuntime
async def main():
    sink = Sink(delayed=True)
    runtime = await ResponseQualityRuntime.create(settings(PATH), "run", sink)
    runtime.offer("trial", "session", "turn", 1, handle=Body("private"), complete=True, reason=None)
    await until(lambda: len(sink.facts) == 1)
    print(str(runtime._directory), flush=True)
    os._exit(0)
asyncio.run(main())
'''.replace("PATH", repr(str(tmp_path)))
    parent = await asyncio.create_subprocess_exec(sys.executable, "-c", script, stdout=asyncio.subprocess.PIPE)
    directory = Path((await asyncio.wait_for(parent.stdout.readline(), 10)).decode().strip())
    await asyncio.wait_for(parent.wait(), 5)
    await until(lambda: not directory.exists())
    assert not list(tmp_path.rglob("*.ready"))


@pytest.mark.asyncio
async def test_unwritable_spool_degrades_to_error_facts_without_aborting_load(tmp_path):
    from perf_benchmark.runtime.response_quality import ResponseQualityRuntime
    blocked = tmp_path / "not-a-directory"
    blocked.write_text("owned by user")
    sink = Sink()
    runtime = await ResponseQualityRuntime.create(settings(blocked), "run", sink)
    body = Body("normal")
    runtime.offer("trial", "session", "turn", 1, handle=body, complete=True, reason=None)
    await runtime.close()
    assert sink.facts[0].reason_codes == ("worker_exited",)
    assert body.released
    assert blocked.read_text() == "owned by user"


@pytest.mark.asyncio
async def test_measurement_writer_failure_still_joins_worker(tmp_path):
    from perf_benchmark.runtime.response_quality import ResponseQualityRuntime
    class FailingSink(Sink):
        async def write_run_measurement(self, name, value):
            if value["phase"] == "draining":
                raise RuntimeError("state writer failed")
            await super().write_run_measurement(name, value)
    runtime = await ResponseQualityRuntime.create(settings(tmp_path), "run", FailingSink())
    try:
        with pytest.raises(RuntimeError, match="state writer failed"):
            await runtime.close()
        assert not runtime._process.is_alive()
    finally:
        if runtime._process.is_alive():
            runtime._process.kill()
            runtime._process.join()
            runtime._stop.set()
            runtime._sender.join()
            runtime._receiver.join()
            runtime._monitor_task.cancel()


@pytest.mark.asyncio
async def test_parent_lock_protects_pending_commit_after_helper_deadline(tmp_path):
    from perf_benchmark.runtime.response_quality import ResponseQualityRuntime
    sink = Sink(delayed=True)
    runtime = await ResponseQualityRuntime.create(settings(tmp_path, drain_timeout_seconds=.05), "run", sink)
    runtime.offer("trial", "session", "turn", 1, handle=Body("normal"), complete=True, reason=None)
    await until(lambda: len(sink.facts) == 1)
    closing = asyncio.create_task(runtime.close())
    await until(lambda: not runtime._process.is_alive())
    second = await ResponseQualityRuntime.create(settings(tmp_path), "second", Sink())
    try:
        assert list(tmp_path.rglob("*.ready"))
    finally:
        sink.receipts[0].set_result(None)
        await closing
        await second.close()


@pytest.mark.asyncio
async def test_terminal_fact_submission_failure_finalizes_owner_state(tmp_path):
    from perf_benchmark.runtime.response_quality import ResponseQualityRuntime
    class FailingSink(Sink):
        def write_quality(self, fact):
            raise RuntimeError("terminal writer failed")
    runtime = await ResponseQualityRuntime.create(settings(tmp_path), "run", FailingSink())
    runtime.offer("trial", "session", "turn", 1, handle=Body("normal"), complete=True, reason=None)
    try:
        with pytest.raises(RuntimeError, match="terminal writer failed"):
            await runtime.close(cancelled=True)
        assert runtime.diagnostics()["phase"] == "finished"
        assert runtime._owner is None
    finally:
        if runtime._owner is not None:
            import os
            os.close(runtime._owner)


@pytest.mark.asyncio
async def test_spool_byte_credit_remains_reserved_until_ack(tmp_path):
    from perf_benchmark.runtime.response_quality import ResponseQualityRuntime
    sink = Sink(delayed=True)
    runtime = await ResponseQualityRuntime.create(settings(tmp_path, spool_bytes=4096), "run", sink)
    for number in range(2):
        runtime.offer("trial", "session", str(number), 1, handle=Body("answer " * 400), complete=True, reason=None)
    await until(lambda: len(sink.facts) == 2)
    assert sum("disk_budget_exhausted" in fact.reason_codes for fact in sink.facts) == 1
    assert runtime.diagnostics()["spool_bytes"] == 2800
    for receipt in sink.receipts:
        receipt.set_result(None)
    await runtime.close()


@pytest.mark.asyncio
async def test_delete_failure_does_not_free_disk_credit_or_claim_cleanup(tmp_path):
    import os
    import shutil
    from perf_benchmark.runtime.response_quality import ResponseQualityRuntime
    if os.geteuid() == 0:
        pytest.skip("permission denial needs an unprivileged user")
    sink = Sink(delayed=True)
    runtime = await ResponseQualityRuntime.create(settings(tmp_path), "run", sink)
    runtime.offer("trial", "session", "turn", 1, handle=Body("normal"), complete=True, reason=None)
    await until(lambda: len(sink.facts) == 1)
    path = next(tmp_path.rglob("*.ready"))
    path.parent.chmod(0o500)
    try:
        sink.receipts[0].set_result(None)
        await until(lambda: runtime.diagnostics()["cleanup_pending"])
        assert runtime.diagnostics()["spool_bytes"] == 6
        assert path.exists()
        with pytest.raises(OSError):
            await runtime.close()
        assert runtime.diagnostics()["cleanup_pending"]
    finally:
        path.parent.chmod(0o700)
        shutil.rmtree(runtime._directory)


@pytest.mark.asyncio
async def test_worker_memory_budget_reduces_checker_concurrency(tmp_path):
    from aiohttp import web
    from aiohttp.test_utils import TestServer
    from perf_benchmark.runtime.response_quality import ResponseQualityRuntime
    active = maximum = started = 0
    release = asyncio.Event()
    async def respond(_):
        nonlocal active, maximum, started
        active += 1
        started += 1
        maximum = max(maximum, active)
        await release.wait()
        active -= 1
        return web.json_response({"choices": [{"message": {"content": json.dumps(
            {"status": "pass", "reason_codes": [], "score": None})}}]})
    app = web.Application()
    app.router.add_post("/judge", respond)
    async with TestServer(app) as server:
        sink = Sink()
        runtime = await ResponseQualityRuntime.create(settings(tmp_path, worker_concurrency=8, judge=dict(
            endpoint=str(server.make_url("/judge")), model="test", timeout_seconds=5)), "run", sink)
        for number in range(4):
            runtime.offer("trial", "session", str(number), 1, handle=Body("normal"), complete=True, reason=None)
        await until(lambda: started == 1)
        await asyncio.sleep(.1)
        assert started == 1
        release.set()
        await runtime.close()
    assert maximum == 1 and len(sink.facts) == 8


def test_script_check_allows_short_quotes_and_names_but_flags_dominant_unexpected_script(tmp_path):
    from perf_benchmark.runtime.response_quality_rules import check_rules
    config = settings(tmp_path, rules={"allowed_scripts": ["han", "latin"]})
    assert check_rules("Alice 引用 ‘こんにちは’ 并说：你好 👩🏽‍💻！", config.rules) == ("pass", ())
    status, reasons = check_rules("Это длинный русский ответ с неподходящей письменностью.", config.rules)
    assert status == "fail" and "unexpected_script" in reasons


@pytest.mark.asyncio
async def test_all_checker_commits_are_required_before_body_deletion(tmp_path):
    from aiohttp import web
    from aiohttp.test_utils import TestServer
    from perf_benchmark.runtime.response_quality import ResponseQualityRuntime
    async def respond(_):
        return web.json_response({"choices": [{"message": {"content": json.dumps(
            {"status": "pass", "reason_codes": [], "score": None})}}]})
    app = web.Application()
    app.router.add_post("/", respond)
    async with TestServer(app) as server:
        sink = Sink(delayed=True)
        runtime = await ResponseQualityRuntime.create(settings(tmp_path, judge=dict(
            endpoint=str(server.make_url("/")), model="test", timeout_seconds=5)), "run", sink)
        runtime.offer("trial", "session", "turn", 1, handle=Body("normal"), complete=True, reason=None)
        await until(lambda: len(sink.facts) == 2)
        sink.receipts[0].set_result(None)
        await asyncio.sleep(.05)
        assert list(tmp_path.rglob("*.ready"))
        assert runtime.diagnostics()["pending"] == 1
        sink.receipts[1].set_result(None)
        await runtime.close()
    assert not list(tmp_path.rglob("*.ready"))


@pytest.mark.asyncio
@pytest.mark.parametrize("cancellations", [1, 2])
async def test_cancel_during_startup_waits_then_closes_owned_process_and_threads(tmp_path, monkeypatch, cancellations):
    from perf_benchmark.runtime.response_quality import ResponseQualityRuntime
    startup_started = threading.Event()
    release_startup = threading.Event()
    instances = []
    original_start = ResponseQualityRuntime._start
    def delayed_start(self):
        instances.append(self)
        startup_started.set()
        release_startup.wait(5)
        original_start(self)
    monkeypatch.setattr(ResponseQualityRuntime, "_start", delayed_start)
    creating = asyncio.create_task(ResponseQualityRuntime.create(settings(tmp_path), "run", Sink()))
    await until(startup_started.is_set)
    for _ in range(cancellations):
        creating.cancel()
        await asyncio.sleep(.02)
    release_startup.set()
    try:
        with pytest.raises(asyncio.CancelledError):
            await creating
        # Cancellation is allowed to propagate only after the still-starting
        # owned thread has joined its new helper and both transfer threads.
        assert instances[0].diagnostics()["phase"] == "finished"
        assert not instances[0]._process.is_alive()
        assert not instances[0]._sender.is_alive()
        assert not instances[0]._receiver.is_alive()
        assert not list(tmp_path.rglob("quality-*"))
    finally:
        await until(lambda: instances[0]._receiver is not None)
        if instances[0].diagnostics()["phase"] != "finished":
            await asyncio.to_thread(instances[0]._close, True)


@pytest.mark.asyncio
async def test_second_transfer_thread_start_failure_closes_partial_resources(tmp_path, monkeypatch):
    from perf_benchmark.runtime.response_quality import ResponseQualityRuntime
    original_thread_start = threading.Thread.start
    instances = []
    original_start = ResponseQualityRuntime._start
    def record_start(self):
        instances.append(self)
        original_start(self)
    def fail_receiver_start(thread):
        if thread.name == "quality-receiver":
            raise RuntimeError("no more threads")
        return original_thread_start(thread)
    monkeypatch.setattr(ResponseQualityRuntime, "_start", record_start)
    monkeypatch.setattr(threading.Thread, "start", fail_receiver_start)
    try:
        sink = Sink()
        runtime = await ResponseQualityRuntime.create(settings(tmp_path), "run", sink)
        runtime.offer("trial", "session", "turn", 1, handle=Body("normal"), complete=True, reason=None)
        await runtime.close()
        assert sink.facts[0].reason_codes == ("worker_exited",)
        assert not runtime._process.is_alive()
        assert not runtime._sender.is_alive()
        assert not runtime._receiver.is_alive()
        assert runtime._owner is None
        assert not list(tmp_path.rglob("quality-*"))
    finally:
        if instances and instances[0]._process.is_alive():
            instance = instances[0]
            instance._stop.set()
            instance._process.kill()
            instance._process.join()
            instance._sender.join()
            instance._connection.close()
            if instance._owner is not None:
                import os
                os.close(instance._owner)


def test_each_checker_clock_starts_after_previous_checker_finishes(tmp_path, monkeypatch):
    import time
    from perf_benchmark.runtime.response_quality_process import _check
    from perf_benchmark.pipeline.contracts.response_quality import QualityIdentity
    def slow_rules(*args):
        time.sleep(.03)
        return 'pass', ()
    monkeypatch.setattr('perf_benchmark.runtime.response_quality_process.check_rules', slow_rules)
    monkeypatch.setattr('perf_benchmark.integrations.response_quality_judge.judge_answer',
                        lambda *args: ('pass', (), None))
    config = settings(tmp_path, judge=dict(endpoint='http://localhost/judge', model='fixture', timeout_seconds=1))
    path = tmp_path / 'answer'
    path.write_text('normal answer')
    facts = tuple(_check(config, QualityIdentity('r', 't', 's', 'turn', 1), path, True, None, time.monotonic()))
    assert facts[1].started_ns >= facts[0].finished_ns
    assert facts[1].finished_ns - facts[1].started_ns < facts[0].finished_ns - facts[0].started_ns


@pytest.mark.asyncio
async def test_expired_run_detail_window_does_not_restart_checker_deadline(tmp_path):
    from datetime import datetime, timedelta, timezone
    from aiohttp import web
    from aiohttp.test_utils import TestServer
    from perf_benchmark.runtime.response_quality import ResponseQualityRuntime
    entered, release = asyncio.Event(), asyncio.Event()
    async def respond(_):
        entered.set()
        await release.wait()
        return web.json_response({})
    app = web.Application()
    app.router.add_post('/', respond)
    async with TestServer(app) as server:
        sink = Sink()
        runtime = await ResponseQualityRuntime.create(settings(tmp_path, judge=dict(
            endpoint=str(server.make_url('/')), model='fixture', timeout_seconds=5)), 'run', sink)
        runtime.offer('trial', 'session', 'turn', 1, handle=Body('answer'), complete=True, reason=None)
        await asyncio.wait_for(entered.wait(), 5)
        try:
            finished = (datetime.now(timezone.utc) - timedelta(days=7, seconds=1)).isoformat()
            await asyncio.wait_for(runtime.close(finished_at=finished), 1)
        finally:
            release.set()
            await runtime.close(cancelled=True)
    assert {fact.checker_id: fact.status for fact in sink.facts} == {'rules': 'pass', 'judge': 'error'}
    assert next(f for f in sink.facts if f.checker_id == 'judge').reason_codes == ('drain_timeout',)


@pytest.mark.asyncio
async def test_stuck_transfer_retains_owner_and_reports_bounded_cleanup_failure(tmp_path, monkeypatch):
    from perf_benchmark.runtime import response_quality as module
    monkeypatch.setattr(module, '_SHUTDOWN_TIMEOUT_SECONDS', .05, raising=False)
    entered, release = threading.Event(), threading.Event()
    class BlockedBody(Body):
        def read_chunk(self, size):
            entered.set()
            release.wait(5)
            return super().read_chunk(size)
    sink = Sink()
    runtime = await module.ResponseQualityRuntime.create(settings(tmp_path), 'run', sink)
    body = BlockedBody('answer')
    runtime.offer('trial', 'session', 'turn', 1, handle=body, complete=True, reason=None)
    await until(entered.is_set)
    closing = asyncio.create_task(runtime.close(cancelled=True))
    try:
        done, _ = await asyncio.wait({closing}, timeout=.3)
        assert done, 'close waited without a bound for the transfer thread'
        with pytest.raises(RuntimeError, match='resource shutdown'):
            await closing
        assert not body.released
        assert runtime.diagnostics()['cleanup_pending']
        assert runtime._owner is not None
        second = await module.ResponseQualityRuntime.create(settings(tmp_path), 'second', Sink())
        try:
            assert runtime._directory.exists()
        finally:
            await second.close()
    finally:
        release.set()
        await asyncio.gather(closing, return_exceptions=True)
        await until(lambda: not runtime._sender.is_alive())
    await until(lambda: runtime._owner is None)
    assert not runtime._directory.exists()
    assert body.released


@pytest.mark.asyncio
async def test_stuck_directory_cleanup_retains_lock_until_cleanup_exits(tmp_path, monkeypatch):
    from perf_benchmark.runtime import response_quality as module
    monkeypatch.setattr(module, '_SHUTDOWN_TIMEOUT_SECONDS', .05, raising=False)
    entered, release = threading.Event(), threading.Event()
    original = module.shutil.rmtree
    def blocked(path, *args, **kwargs):
        entered.set()
        release.wait(5)
        return original(path, *args, **kwargs)
    runtime = await module.ResponseQualityRuntime.create(settings(tmp_path), 'run', Sink())
    monkeypatch.setattr(module.shutil, 'rmtree', blocked)
    closing = asyncio.create_task(runtime.close())
    try:
        await until(entered.is_set)
        done, _ = await asyncio.wait({closing}, timeout=.3)
        assert done, 'close waited without a bound for filesystem cleanup'
        with pytest.raises(RuntimeError, match='spool cleanup'):
            await closing
        assert runtime._owner is not None
        assert runtime.diagnostics()['cleanup_pending']
    finally:
        release.set()
        await asyncio.gather(closing, return_exceptions=True)
    await until(lambda: runtime._owner is None)
    assert not runtime._directory.exists()
    assert not runtime.diagnostics()['cleanup_pending']


@pytest.mark.asyncio
async def test_worker_diagnostics_report_reserved_copy_and_queue_high_water(tmp_path):
    from aiohttp import web
    from aiohttp.test_utils import TestServer
    from perf_benchmark.runtime.response_quality import ResponseQualityRuntime
    entered, release = asyncio.Event(), asyncio.Event()
    async def respond(_):
        entered.set()
        await release.wait()
        return web.json_response({'choices': [{'message': {'content': json.dumps(
            {'status': 'pass', 'reason_codes': [], 'score': None})}}]})
    app = web.Application()
    app.router.add_post('/', respond)
    async with TestServer(app) as server:
        sink = Sink()
        config = settings(tmp_path, judge=dict(endpoint=str(server.make_url('/')), model='fixture', timeout_seconds=5))
        runtime = await ResponseQualityRuntime.create(config, 'run', sink)
        runtime.offer('trial', 'session', 'first', 1, handle=Body('answer'), complete=True, reason=None)
        try:
            await asyncio.wait_for(entered.wait(), 5)
            state = runtime.diagnostics()
            assert state['active_checkers'] == 1
            assert 0 < state['worker_copy_reserved_bytes'] <= config.worker_memory_bytes
            assert state['queue_wait_ns_max'] > 0
            runtime.offer('trial', 'session', 'second', 1, handle=Body('answer'), complete=True, reason=None)
        finally:
            release.set()
            await runtime.close()
    state = runtime.diagnostics()
    assert state['worker_copy_reserved_bytes'] == 0
    assert state['worker_copy_high_water_bytes'] == config.worker_slot_bytes
    assert state['pending_high_water'] == 2
    assert state['started_jobs'] == 2
    assert state['queue_wait_ns_total'] >= state['queue_wait_ns_max'] > 0


@pytest.mark.asyncio
async def test_cancel_while_publishing_drain_state_still_closes_owned_resources(tmp_path):
    from perf_benchmark.runtime.response_quality import ResponseQualityRuntime
    entered, release = asyncio.Event(), asyncio.Event()
    class SlowStateSink(Sink):
        async def write_run_measurement(self, name, value):
            if value['phase'] == 'draining':
                entered.set()
                await release.wait()
            await super().write_run_measurement(name, value)
    runtime = await ResponseQualityRuntime.create(settings(tmp_path), 'run', SlowStateSink())
    closing = asyncio.create_task(runtime.close())
    try:
        await entered.wait()
        closing.cancel()
        release.set()
        with pytest.raises(asyncio.CancelledError):
            await closing
        assert not runtime._process.is_alive()
        assert runtime._owner is None
        assert runtime.diagnostics()['phase'] == 'finished'
    finally:
        release.set()
        if runtime._process.is_alive():
            await runtime.close(cancelled=True)


@pytest.mark.asyncio
async def test_live_process_after_kill_deadline_keeps_spool_owned(tmp_path, monkeypatch):
    from perf_benchmark.runtime import response_quality as module
    shutdown_timeout = module._SHUTDOWN_TIMEOUT_SECONDS
    monkeypatch.setattr(module, '_SHUTDOWN_TIMEOUT_SECONDS', .05)
    runtime = await module.ResponseQualityRuntime.create(settings(tmp_path), 'run', Sink())
    terminate = runtime._process.terminate
    monkeypatch.setattr(runtime._process, 'terminate', lambda: None)
    monkeypatch.setattr(runtime._process, 'kill', lambda: None)
    try:
        with pytest.raises(RuntimeError, match='resource shutdown'):
            await runtime.close(cancelled=True)
        assert runtime._process.is_alive()
        assert runtime._directory.exists()
        assert runtime._owner is not None
        assert runtime.diagnostics()['cleanup_pending']
    finally:
        # The short deadline injects the shutdown failure, not teardown failure.
        monkeypatch.setattr(module, '_SHUTDOWN_TIMEOUT_SECONDS', shutdown_timeout)
        terminate()
        # The late-cleanup thread owns reaping. A competing join can return
        # after waitpid consumed the exit but before it published returncode,
        # so transport-thread exit alone is not a completed cleanup boundary.
        # Owner release precedes connection.close inside the same cleanup.
        await until(lambda: runtime._owner is None and runtime._connection.closed)
    assert not runtime._process.is_alive()
    assert not runtime._sender.is_alive() and not runtime._receiver.is_alive()
    assert runtime._connection.closed
    assert not runtime._directory.exists()


@pytest.mark.asyncio
@pytest.mark.parametrize("eof_before_close", [False, True])
@pytest.mark.parametrize("writer_failed", [False, True])
async def test_late_worker_exit_releases_owner_and_only_removes_committed_spool(
    tmp_path, monkeypatch, eof_before_close, writer_failed,
):
    import fcntl
    import multiprocessing
    import os
    from functools import partial
    from perf_benchmark.runtime import response_quality as module

    context = multiprocessing.get_context("spawn")
    pipe_close, exit_release = context.Event(), context.Event()
    monkeypatch.setattr(module, "_SHUTDOWN_TIMEOUT_SECONDS", .05)
    monkeypatch.setattr(module, "process_main", partial(
        _worker_with_controlled_late_exit, pipe_close=pipe_close, exit_release=exit_release,
    ))
    sink = Sink(delayed=True)
    runtime = await module.ResponseQualityRuntime.create(settings(tmp_path), "run", sink)
    terminate = runtime._process.terminate
    monkeypatch.setattr(runtime._process, "terminate", lambda: None)
    monkeypatch.setattr(runtime._process, "kill", lambda: None)
    runtime.offer("trial", "session", "turn", 1, handle=None, complete=False, reason="no_text")
    if writer_failed:
        sink.receipts[0].set_exception(RuntimeError("formal writer failed"))
    else:
        sink.receipts[0].set_result(None)
    try:
        if eof_before_close:
            pipe_close.set()
            await until(lambda: not runtime._receiver.is_alive())
        with pytest.raises(RuntimeError, match="formal writer failed" if writer_failed else "resource shutdown"):
            await runtime.close(cancelled=True)
        pipe_close.set()
        await until(lambda: not runtime._sender.is_alive() and not runtime._receiver.is_alive())
        assert runtime._process.is_alive()
        assert runtime._directory.exists() and runtime._owner is not None
        assert runtime.diagnostics()["cleanup_pending"]
        descriptor = os.open(runtime._directory / "owner.lock", os.O_RDWR)
        try:
            with pytest.raises(BlockingIOError):
                fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        finally:
            os.close(descriptor)

        exit_release.set()
        await until(lambda: not runtime._process.is_alive())
        await until(lambda: runtime._owner is None)
        assert runtime._connection.closed
        if writer_failed:
            assert (runtime._directory / "captured.ready").read_bytes() == b"private captured answer"
            assert runtime.diagnostics()["cleanup_pending"]
        else:
            assert not runtime._directory.exists()
            assert not runtime.diagnostics()["cleanup_pending"]
    finally:
        pipe_close.set()
        exit_release.set()
        if runtime._process.is_alive():
            terminate()
        await asyncio.to_thread(runtime._process.join, 2)
        await until(lambda: not runtime._sender.is_alive() and not runtime._receiver.is_alive())
        runtime._release_owner_if_idle()


@pytest.mark.asyncio
@pytest.mark.parametrize("exit_before_start_failure", [False, True])
async def test_late_cleanup_start_failure_preserves_live_owner_and_releases_idle_owner(
    tmp_path, monkeypatch, exit_before_start_failure,
):
    import multiprocessing
    from functools import partial
    from perf_benchmark.runtime import response_quality as module

    context = multiprocessing.get_context("spawn")
    pipe_close, exit_release = context.Event(), context.Event()
    monkeypatch.setattr(module, "_SHUTDOWN_TIMEOUT_SECONDS", .05)
    monkeypatch.setattr(module, "process_main", partial(
        _worker_with_controlled_late_exit, pipe_close=pipe_close, exit_release=exit_release,
    ))
    runtime = await module.ResponseQualityRuntime.create(settings(tmp_path), "run", Sink())
    terminate = runtime._process.terminate
    monkeypatch.setattr(runtime._process, "terminate", lambda: None)
    monkeypatch.setattr(runtime._process, "kill", lambda: None)
    start = threading.Thread.start

    def fail_late_cleanup(thread):
        if thread.name != "quality-late-cleanup":
            return start(thread)
        if exit_before_start_failure:
            pipe_close.set()
            exit_release.set()
            runtime._process.join(2)
            runtime._sender.join(2)
            runtime._receiver.join(2)
            assert not runtime._process.is_alive()
            assert not runtime._sender.is_alive() and not runtime._receiver.is_alive()
        raise RuntimeError("late cleanup start failed")

    monkeypatch.setattr(threading.Thread, "start", fail_late_cleanup)
    try:
        with pytest.raises(RuntimeError, match="late cleanup start failed"):
            await runtime.close(cancelled=True)
        assert (runtime._directory / "captured.ready").read_bytes() == b"private captured answer"
        assert runtime.diagnostics()["cleanup_pending"]
        if exit_before_start_failure:
            assert runtime._owner is None
            assert runtime._connection.closed
        else:
            assert runtime._process.is_alive()
            assert runtime._owner is not None
            pipe_close.set()
            exit_release.set()
            await asyncio.to_thread(runtime._process.join, 2)
            await until(lambda: not runtime._sender.is_alive() and not runtime._receiver.is_alive())
            # A failed thread start must not prevent later idle-release callbacks.
            runtime._release_owner_if_idle()
            assert runtime._owner is None
        assert runtime._directory.exists()
        with pytest.raises(RuntimeError, match="resource shutdown"):
            await runtime.close(cancelled=True)
    finally:
        pipe_close.set()
        exit_release.set()
        if runtime._process.is_alive():
            terminate()
        await asyncio.to_thread(runtime._process.join, 2)
        await until(lambda: not runtime._sender.is_alive() and not runtime._receiver.is_alive())
        runtime._release_owner_if_idle()
