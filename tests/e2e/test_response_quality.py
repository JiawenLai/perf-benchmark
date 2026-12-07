"""Native HTTP -> helper process -> commit receipts -> SQLite/Parquet closure."""
import asyncio
import json

from aiohttp import web
from aiohttp.test_utils import TestServer

from perf_benchmark.core.launch_environment import launch_environment
from perf_benchmark.pipeline.coordinator import Coordinator
from perf_benchmark.plugins.saver.sqlite import SQLiteResultReader, SQLiteSaver, archive
from perf_benchmark.runtime.response_quality import ResponseQualityRuntime
from tests.core.test_response_quality_settings import enabled_config
from tests.e2e.test_normalization_plugins import _config


async def test_quality_does_not_gate_load_and_drains_before_sealing(tmp_path, monkeypatch, capsys):
    monkeypatch.delenv("REPLAY_QUALITY_TEST_KEY", raising=False)
    sealing = tmp_path / "sealing"
    sealing.mkdir()
    monkeypatch.setattr(archive, "_sealing_root", lambda: sealing)
    source, database, spool = tmp_path / "input.jsonl", tmp_path / "run.sqlite", tmp_path / "spool"
    prompt, reference, answer = "PROMPT_PRIVATE_831", "REFERENCE_PRIVATE_832", "ANSWER_PRIVATE_833"
    source.write_text("\n".join(json.dumps({"id": str(i), "question": prompt, "answer": reference,
        "input_tokens": 4, "output_tokens": 2}) for i in range(2)))
    judged, requests = [], []
    release_judge, both_sent, judge_started = asyncio.Event(), asyncio.Event(), asyncio.Event()
    quality_ready = asyncio.Event()
    create_quality = ResponseQualityRuntime.create

    async def start_quality(cls, *args, **kwargs):
        runtime = await create_quality(*args, **kwargs)
        quality_ready.set()
        return runtime

    monkeypatch.setattr(ResponseQualityRuntime, "create", classmethod(start_quality))

    async def target(request):
        requests.append(await request.json())
        if len(requests) == 2:
            both_sent.set()
        return web.Response(content_type="text/event-stream", text="".join(
            "data: " + json.dumps(event) + "\n\n" for event in (
                {"choices": [{"index": 0, "delta": {"content": answer}}]},
                {"choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}]},
                {"choices": [], "usage": {"prompt_tokens": 4, "completion_tokens": 2, "total_tokens": 6}},
            )) + "data: [DONE]\n\n")

    async def judge(request):
        assert request.headers["Authorization"] == "Bearer replay-quality-fixture"
        body = await request.json()
        judged.append(body["messages"])
        judge_started.set()
        await release_judge.wait()
        return web.json_response({"choices": [{"message": {"content": json.dumps(
            {"status": "pass", "reason_codes": [], "score": 1})}}]})

    app = web.Application()
    app.router.add_post("/v1/chat/completions", target)
    app.router.add_post("/judge", judge)
    async with TestServer(app) as server:
        config = _config(source, "gsm8k", {}, str(server.make_url("/")).rstrip("/"), database)
        config["pipeline"]["selector"] = {"plugin": "all", "settings": {}}
        config["pipeline"]["scheduler"]["settings"]["stop"] = {"session_count": 2}
        config["response_quality"] = enabled_config(spool_directory=str(spool), judge={"enabled": True,
            "endpoint": str(server.make_url("/judge")), "model": "fixture-judge", "timeout_seconds": 10,
            "api_key_env": "REPLAY_QUALITY_TEST_KEY"})
        with launch_environment({"REPLAY_QUALITY_TEST_KEY": "replay-quality-fixture"}):
            task = asyncio.create_task(Coordinator().execute(config, base_dir=tmp_path))
        started = asyncio.create_task(quality_ready.wait())
        try:
            # The 10-second load check starts after real worker startup, rather
            # than charging dataset preparation and process spawn to judge blocking.
            # Preparation has its own watchdog so an early hang still fails here.
            async with asyncio.timeout(30):
                await asyncio.wait((started, task), return_when=asyncio.FIRST_COMPLETED)
            if not quality_ready.is_set():
                run = await task
                raise AssertionError(f"Run ended before quality startup: {run.status}")
            await asyncio.wait_for(both_sent.wait(), 10)
            await asyncio.wait_for(judge_started.wait(), 10)
            assert not task.done()
            assert not archive.archive_path(database).exists()
            assert list(spool.rglob("*.ready"))
            release_judge.set()
            run = await asyncio.wait_for(task, 15)
        finally:
            release_judge.set()
            # Keep startup, writer and worker ownership inside this test even if
            # a barrier or assertion fails, before servers/monkeypatches unwind.
            started.cancel()
            if not task.done():
                task.cancel()
            await asyncio.gather(started, task, return_exceptions=True)
    assert run.status == "succeeded"
    assert len(judged) == 2
    assert all(messages[1] == {"role": "user", "content": answer} for messages in judged)
    assert prompt not in json.dumps(judged) and reference not in json.dumps(judged)

    def read_results():
        hot, cold = SQLiteResultReader(database), SQLiteSaver.open_reader(str(database))
        summaries = hot.quality_summary(run.id)
        assert summaries == cold.quality_summary(run.id)
        assert hot.quality_page(run.id) == cold.quality_page(run.id)
        return summaries, hot.measurements(run.id, scope="run", scope_id=run.id), tuple(hot.iter_turn_records(run.id))

    summaries, measurements, turns = await asyncio.to_thread(read_results)
    assert len(summaries) == 2
    for summary in summaries:
        assert (summary.expected_count, summary.recorded_count, summary.pass_count, summary.missing_count) == (2, 2, 2, 0)
    assert len(turns) == 2
    assert measurements["response_quality_state"]["phase"] == "finished"
    assert archive.archive_path(database).exists()
    assert not list(spool.rglob("*.ready")) and not list(spool.rglob("*.part"))
    assert answer.encode() not in database.read_bytes()
    assert b"replay-quality-fixture" not in database.read_bytes()
    assert answer not in repr(turns) and answer not in repr(measurements)
    captured = capsys.readouterr()
    assert answer not in captured.out + captured.err
