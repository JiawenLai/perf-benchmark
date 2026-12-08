"""Direct OpenQA requests, independent Saver and Inspector, and sealed results."""
import asyncio
import json
from pathlib import Path

from aiohttp import web
from aiohttp.test_utils import TestServer
import pytest

from perf_benchmark.app.config import load_config
from perf_benchmark.app.task_stop import GRACE_SECONDS
from perf_benchmark.pipeline.coordinator import Coordinator
from perf_benchmark.plugins.saver.sqlite import SQLiteResultReader, SQLiteSaver
from perf_benchmark.plugins.saver.sqlite.archive import archive_path
from perf_benchmark.runtime.cancellation import CancellationToken


EXAMPLE = Path(__file__).resolve().parents[2] / "examples" / "response-inspector.yaml"


async def test_inspector_requires_body_store_before_run(tmp_path):
    config, _ = load_config(EXAMPLE)
    del config["pipeline"]["saver"]["settings"]["body_store"]
    with pytest.raises(ValueError, match="body_store.enabled"):
        await Coordinator().execute(config, base_dir=tmp_path)
    assert not list(tmp_path.iterdir())


async def test_capture_handle_cannot_have_two_consumers(tmp_path):
    from tests.core.test_response_quality_settings import enabled_config

    config, _ = load_config(EXAMPLE)
    config["response_quality"] = enabled_config()
    with pytest.raises(ValueError, match="exclusive answer capture"):
        await Coordinator().execute(config, base_dir=tmp_path)
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("stream", [False, True], ids=["final-text", "chat-sse"])
async def test_committed_verdict_visible_during_workload(tmp_path, tokenizer_path, monkeypatch, stream):
    monkeypatch.setenv("DEEPSEEK_API_KEY", "judge-only-key")
    from perf_benchmark.plugins.saver.sqlite import archive
    sealing = tmp_path / "sealing"
    sealing.mkdir()
    monkeypatch.setattr(archive, "_sealing_root", lambda: sealing)
    config, directory = load_config(EXAMPLE)
    run_id = "run-inspector-test"
    db = tmp_path / "results.sqlite"
    spool = tmp_path / run_id / "response-bodies"
    pipeline = config["pipeline"]
    pipeline["normalization"]["settings"]["tokenizer_path"] = str(tokenizer_path)
    pipeline["scheduler"]["settings"].update(max_concurrency=1, stop={"session_count": 2})
    pipeline["saver"]["settings"].update(path=str(db), body_store={"enabled": True})
    pipeline["exporter"]["plugins"].append({"plugin": "html", "settings": {"output": str(tmp_path / "report.html")}})
    inspector = pipeline["exporter"]["plugins"][0]["settings"]
    inspector["drain_timeout_seconds"] = 5
    judged = []
    requests = []
    unblock = asyncio.Event()
    second = asyncio.Event()
    marker = "INSPECTOR_PRIVATE_RESPONSE"

    async def judge(request):
        assert request.headers["Authorization"] == "Bearer judge-only-key"
        value = await request.json()
        assert value["model"] == inspector["modelid"]
        # With client concurrency 1 the second target request must arrive while the first judge is blocked.
        await asyncio.wait_for(second.wait(), timeout=10)
        text = value["messages"][1]["content"]
        assert text in {f"{marker}-1", f"{marker}-2"}
        judged.append(text)
        score = 0.81 if text.endswith("-1") else 0.8
        return web.json_response({"choices": [{"finish_reason": "stop", "message": {
            "content": json.dumps({"has_issue": True, "confidence": score})}}]})

    async def target(request):
        requests.append(await request.json())
        assert "How many days" in requests[-1]["messages"][-1]["content"]
        index = len(requests)
        text = f"{marker}-{index}"
        usage = {"prompt_tokens": 8, "completion_tokens": 3}
        if stream:
            frames = [
                {"choices": [{"index": 0, "delta": {"content": part}}]}
                for part in (marker, f"-{index}")
            ] + [{"choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}]},
                 {"choices": [], "usage": usage}]
            wire = "".join(f"data: {json.dumps(frame)}\n\n" for frame in frames) + "data: [DONE]\n\n"
        if index == 2:
            second.set()
            await unblock.wait()
        if stream:
            response = web.StreamResponse(headers={"Content-Type": "text/event-stream"})
            await response.prepare(request)
            await response.write(wire[:19].encode())
            await response.write(wire[19:].encode())
            await response.write_eof()
            return response
        return web.json_response({"choices": [{"message": {"role": "assistant", "content": text},
                                               "finish_reason": "stop"}],
                                  "usage": usage})

    app = web.Application()
    app.router.add_post("/v1/chat/completions", target)
    app.router.add_post("/judge", judge)
    async with TestServer(app) as server:
        inspector["url"] = str(server.make_url("/judge"))
        pipeline["executor"]["settings"].update(base_url=str(server.make_url("")).rstrip("/"), stream=stream)
        run_task = asyncio.create_task(Coordinator().execute(config, base_dir=directory, run_id=run_id))
        try:
            async with asyncio.timeout(25):
                while not second.is_set():
                    if run_task.done():
                        await run_task
                        pytest.fail("Run finished before the second Router request")
                    await asyncio.sleep(0.05)
                live = SQLiteResultReader(db)
                while (await asyncio.to_thread(live.inspection_summary, run_id))["issue_count"] != 1:
                    await asyncio.sleep(0.05)
            assert not run_task.done()
        finally:
            unblock.set()
            run = await asyncio.wait_for(run_task, timeout=60)
    assert run.status == "succeeded" and len(judged) == 2
    assert (tmp_path / "report.html").is_file()
    assert 'id="response-inspector"' in (tmp_path / "report.html").read_text()
    assert not list(spool.glob("bodies/*.txt"))
    assert [p.read_text() for p in spool.glob("review/*.txt")] == [f"{marker}-2"]
    assert (spool / "index.sqlite").is_file()
    for reader in (SQLiteResultReader(db), SQLiteSaver.open_reader(str(db))):
        summary = reader.inspection_summary(run_id)
        assert (summary["issue_count"], summary["review_count"], summary["auto_count"]) == (1, 1, 1)
        assert summary["issue_rate"] == 1
        assert summary["source_coverage"]["saved"] == summary["matched_count"] == 2
        assert summary["coverage"] == 1 and summary["expected_attempts"] == 2
        assert {(row["turn_id"], row["status"], row["attempt_no"])
                for row in reader.inspection_page(run_id)["items"]} == {
                    (f"{run_id}:trial-1:turn-0-0", "issue", 1), (f"{run_id}:trial-1:turn-1-0", "review", 1)}
    for path in (db, tmp_path / "report.html"):
        data = path.read_bytes()
        assert marker.encode() not in data and b"judge-only-key" not in data


@pytest.mark.parametrize("observation_enabled", [False, True], ids=["attempt-identity", "with-observation"])
async def test_cancelling_with_blocked_judge_seals_partial_results_before_workbench_deadline(
    tmp_path, monkeypatch, observation_enabled,
):
    monkeypatch.setenv("DEEPSEEK_API_KEY", "judge-only-key")
    config, directory = load_config(EXAMPLE)
    config["observation"] = {"enabled": observation_enabled, "trace_mode": "observe" if observation_enabled else "benchmark", "trace_export": False}
    pipeline = config["pipeline"]
    run_id = "run-cancel-inspector"
    trial_id = run_id + ":trial-1"
    turn_id = trial_id + ":turn-0-0"
    db, spool = tmp_path / "results.sqlite", tmp_path / run_id / "response-bodies"
    pipeline["scheduler"]["settings"].update(max_concurrency=1, stop={"session_count": 2})
    pipeline["saver"]["settings"] = {"path": str(db), "body_store": {"enabled": True}}
    cancellation = CancellationToken()
    first = asyncio.Event()
    second_request, judge_started = asyncio.Event(), asyncio.Event()
    release_target, release_judge = asyncio.Event(), asyncio.Event()
    answer = "answer awaiting the inspector"

    async def judge(request):
        await request.read()
        judge_started.set()
        await release_judge.wait()
        return web.json_response({"choices": [{"finish_reason": "stop", "message": {
            "content": json.dumps({"has_issue": False, "confidence": 0.95})}}]})

    async def target(request):
        if first.is_set():
            second_request.set()
            await release_target.wait()
        first.set()
        return web.json_response({"choices": [{"message": {"role": "assistant", "content": answer},
                                               "finish_reason": "stop"}]})

    app = web.Application()
    app.router.add_post("/v1/chat/completions", target)
    app.router.add_post("/judge", judge)
    async with TestServer(app) as server:
        pipeline["executor"]["settings"].update(base_url=str(server.make_url("")).rstrip("/"), stream=False)
        pipeline["exporter"]["plugins"][0]["settings"]["url"] = str(server.make_url("/judge"))
        task = asyncio.create_task(Coordinator().execute(config, base_dir=directory, run_id=run_id,
                                                          cancellation=cancellation))
        try:
            async with asyncio.timeout(25):
                await second_request.wait()
                await judge_started.wait()
            cancellation.cancel("user_cancelled")
            done, _ = await asyncio.wait({task}, timeout=GRACE_SECONDS)
            assert task in done, "Inspector prevented a cancelled Run from sealing before the workbench stop deadline"
            assert (await task).status == "cancelled"
        finally:
            release_judge.set()
            release_target.set()
            cancellation.cancel("user_cancelled")
            await asyncio.wait_for(task, timeout=20)

    assert [path.read_text() for path in spool.glob("**/bodies/*.txt")] == [answer]
    assert archive_path(db).is_dir()
    for reader in (SQLiteResultReader(db), SQLiteSaver.open_reader(str(archive_path(db)))):
        assert reader.run_record(run_id).status == "cancelled"
        assert reader.request_page(run_id, scope="attempt", trial_id=trial_id, turn_id=turn_id)["total"] == 1
        summary = reader.inspection_summary(run_id)
        assert summary["worker_state"] == "interrupted"
        assert summary["source_coverage"]["pending"] == 1 and summary["coverage"] == 0
        # The second Attempt was cancelled before receiving any answer.
        assert summary["recorded_attempts"] == 2 and summary["incomplete_count"] == 1
        skipped, = reader.inspection_page(run_id)["items"]
        assert skipped["turn_id"] == trial_id + ":turn-1-0"
        assert skipped["status"] == "incomplete" and skipped["reason"] == "cancelled"


@pytest.mark.parametrize("enabled", [False, True])
async def test_direct_target_retains_failed_checks(tmp_path, monkeypatch, enabled):
    from perf_benchmark.plugins.saver.sqlite.archive import read_info

    config, directory = load_config(EXAMPLE)
    pipeline = config["pipeline"]
    config["observation"] = {"enabled": False}
    db, spool = tmp_path / "results.sqlite", tmp_path / "direct" / "response-bodies"
    pipeline["scheduler"]["settings"].update(max_concurrency=1, stop={"session_count": 1})
    pipeline["saver"]["settings"] = {"path": str(db)}
    judge_calls = []
    requests = []

    async def target(request):
        requests.append(request.path)
        assert spool.exists() is enabled
        return web.json_response({"choices": [{"message": {"role": "assistant", "content": "ok"},
                                               "finish_reason": "stop"}]})

    async def judge(request):
        judge_calls.append(request.path)
        return web.Response(status=500)

    app = web.Application()
    app.router.add_post("/v1/chat/completions", target)
    app.router.add_post("/judge", judge)
    async with TestServer(app) as server:
        pipeline["executor"]["settings"].update(base_url=str(server.make_url("")).rstrip("/"), stream=False)
        if enabled:
            monkeypatch.setenv("DEEPSEEK_API_KEY", "judge-key")
            pipeline["saver"]["settings"]["body_store"] = {"enabled": True}
            pipeline["exporter"]["plugins"][0]["settings"].update(url=str(server.make_url("/judge")), max_retries=0)
        else:
            pipeline["exporter"]["plugins"] = []
        run = await Coordinator().execute(config, base_dir=directory, run_id="direct")

    assert run.status == "succeeded" and requests == ["/v1/chat/completions"]
    assert judge_calls == (["/judge"] if enabled else [])
    assert [f.read_text() for f in spool.glob("review/*.txt")] == (["ok"] if enabled else [])
    assert spool.exists() is enabled
    archive = archive_path(db)
    assert (archive / "summary" / "inspection_counts.parquet").exists() is enabled
    assert (read_info(archive).get("inspection_schema") == 1) is enabled
    for reader in (SQLiteResultReader(db), SQLiteSaver.open_reader(str(db))):
        summary = reader.inspection_summary(run.id)
        assert summary["availability"] == ("no_auto_decisions" if enabled else "disabled")
        assert summary["issue_count"] is None and summary["matched_count"] == int(enabled)
        if enabled:
            assert summary["recorded_attempts"] == 1 and summary["source_coverage"]["saved"] == 1
            assert summary["coverage"] == 0
            assert reader.inspection_page(run.id)["items"][0]["reason"] == "judge_http_500"
        else:
            assert reader.inspection_page(run.id) == {"items": (), "total": 0}


async def test_openqa_rejection_is_recorded_without_blocking_parallel_judges(tmp_path, monkeypatch):
    monkeypatch.setenv("DEEPSEEK_API_KEY", "judge-key")
    config, directory = load_config(EXAMPLE)
    pipeline = config["pipeline"]
    db = tmp_path / "runs" / "bounded" / "results.sqlite"
    db.parent.mkdir(parents=True)
    pipeline["saver"]["settings"] = {
        "path": str(db), "body_store": {"enabled": True, "queue_bytes": 64},
    }
    pipeline["scheduler"]["settings"].update(max_concurrency=1, stop={"session_count": 3})
    answers = iter(["a" * 65, "one", "two"])
    calls = []
    both = asyncio.Event()

    async def target(request):
        return web.json_response({"choices": [{"message": {"role": "assistant", "content": next(answers),
                                                              "reasoning_content": "not visible"},
                                               "finish_reason": "stop"}]})

    async def judge(request):
        calls.append((await request.json())["messages"][1]["content"])
        if len(calls) == 2:
            both.set()
        await asyncio.wait_for(both.wait(), 3)
        return web.json_response({"choices": [{"finish_reason": "stop", "message": {
            "content": json.dumps({"has_issue": False, "confidence": .99})}}]})

    app = web.Application()
    app.router.add_post("/v1/chat/completions", target)
    app.router.add_post("/judge", judge)
    async with TestServer(app) as server:
        pipeline["executor"]["settings"].update(base_url=str(server.make_url("")).rstrip("/"), stream=False)
        pipeline["exporter"]["plugins"][0]["settings"].update(
            url=str(server.make_url("/judge")), concurrency=2, max_retries=0)
        run = await Coordinator().execute(config, base_dir=directory, run_id="bounded")

    assert run.status == "succeeded" and sorted(calls) == ["one", "two"]
    from perf_benchmark.pipeline.contracts.results import AttemptResultRecord

    page = await asyncio.to_thread(SQLiteResultReader(db).read_updates, limit=5000)
    attempts = [u.record for u in page.updates if isinstance(u.record, AttemptResultRecord)]
    assert len(attempts) == 3
    assert {a.turn_id: a.measurements["inspection_skip_reason"] for a in attempts
            if "inspection_skip_reason" in a.measurements} == {"bounded:trial-1:turn-0-0": "queue_full"}
    store = db.parent / "response-bodies"
    assert (store / "index.sqlite").is_file() and not list(store.rglob("*.txt"))
    for reader in (SQLiteResultReader(db), SQLiteSaver.open_reader(str(db))):
        summary = reader.inspection_summary(run.id)
        assert summary["coverage"] == 2 / 3 and summary["incomplete_count"] == 1
        assert summary["source_coverage"]["queue_full"] == 1
        rows = reader.inspection_page(run.id)["items"]
        skipped, = [r for r in rows if r["status"] == "incomplete"]
        assert skipped["reason"] == "queue_full" and skipped["turn_id"].endswith(":turn-0-0")
        assert skipped["attempt_no"] == 1 and skipped["body_sha256"] is None


@pytest.mark.parametrize("stream", [False, True])
async def test_partial_and_tool_answers_are_retained_without_judging(tmp_path, monkeypatch, stream):
    monkeypatch.setenv("DEEPSEEK_API_KEY", "judge-only-key")
    config, directory = load_config(EXAMPLE)
    pipeline = config["pipeline"]
    database = tmp_path / "results.sqlite"
    pipeline["saver"]["settings"]["path"] = str(database)
    pipeline["scheduler"]["settings"].update(max_concurrency=1, stop={"session_count": 3})
    reasons = iter(["content_filter", "tool_calls", None])
    judged = []

    async def target(request):
        reason = next(reasons)
        text = "prefix-" + str(reason)
        if stream:
            frames = [{"choices": [{"index": 0, "delta": {"content": text}}]},
                      {"choices": [{"index": 0, "delta": {}, "finish_reason": reason}]}]
            return web.Response(content_type="text/event-stream", text="".join(
                f"data: {json.dumps(frame)}\n\n" for frame in frames) + "data: [DONE]\n\n")
        return web.json_response({"choices": [{"message": {"role": "assistant", "content": text},
                                               "finish_reason": reason}]})

    async def judge(request):
        judged.append(True)
        return web.json_response({"choices": [{"finish_reason": "stop", "message": {
            "content": json.dumps({"has_issue": False, "confidence": .99})}}]})

    app = web.Application()
    app.router.add_post("/v1/chat/completions", target)
    app.router.add_post("/judge", judge)
    async with TestServer(app) as server:
        pipeline["executor"]["settings"].update(base_url=str(server.make_url("")).rstrip("/"), stream=stream)
        pipeline["exporter"]["plugins"][0]["settings"]["url"] = str(server.make_url("/judge"))
        run = await Coordinator().execute(config, base_dir=directory, run_id="partial")

    assert run.status == "succeeded" and not judged
    reader = SQLiteSaver.open_reader(str(database))
    assert reader.inspection_summary(run.id)["coverage"] == 0
    assert {(r["status"], r["reason"]) for r in reader.inspection_page(run.id)["items"]} == {
        ("incomplete", "content_filter"), ("not_applicable", "tool_call"), ("incomplete", "missing_finish_reason")}
    assert {f.read_text() for f in (tmp_path / "partial" / "response-bodies" / "bodies").glob("*.txt")} == {
        "prefix-content_filter", "prefix-tool_calls", "prefix-None"}
