"""Real Runner, gateway trace propagation, separate Saver and Inspector, and sealed results."""
import asyncio
import json
from pathlib import Path

import aiohttp
from aiohttp import web
from aiohttp.test_utils import TestServer
import pytest

from perf_benchmark.app.config import load_config
from perf_benchmark.app.task_stop import GRACE_SECONDS
from perf_benchmark.pipeline.coordinator import Coordinator
from perf_benchmark.pipeline.results.inspection import InspectionRun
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
    spool = tmp_path / "spool"
    pipeline = config["pipeline"]
    pipeline["normalization"]["settings"]["tokenizer_path"] = str(tokenizer_path)
    pipeline["scheduler"]["settings"].update(max_concurrency=1, stop={"session_count": 2})
    pipeline["saver"]["settings"].update(path=str(db), body_store={"enabled": True, "path": str(spool)})
    pipeline["exporter"]["plugins"].append({"plugin": "html", "settings": {"output": str(tmp_path / "report.html")}})
    inspector = pipeline["exporter"]["plugins"][0]["settings"]
    inspector["drain_timeout_seconds"] = 5
    judged = []
    mirror_tasks = []
    unblock = asyncio.Event()
    second = asyncio.Event()
    closing = asyncio.Event()
    marker = "INSPECTOR_PRIVATE_RESPONSE"

    close = InspectionRun.close

    async def observe_close(self, *args, **kwargs):
        closing.set()
        await close(self, *args, **kwargs)

    monkeypatch.setattr(InspectionRun, "close", observe_close)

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

    async with aiohttp.ClientSession() as client:
        async def mirror(trace, index, payload):
            manifest = json.loads((spool / run_id / "gateway.json").read_text())
            if index == 2:
                # The gateway already returned this answer. Its independent queue delivers it during shutdown.
                await asyncio.wait_for(closing.wait(), timeout=15)
                await asyncio.sleep(0.04)
            async with client.post(manifest["gateway_endpoint"], json={
                "run_id": run_id, "source_request_id": f"gw-{index}", "traceparent": trace,
                **payload, "complete": True,
            }) as res:
                assert res.status < 300, await res.text()

        async def target(request):
            index = len(mirror_tasks) + 1
            text = f"{marker}-{index}"
            usage = {"prompt_tokens": 8, "completion_tokens": 3}
            if stream:
                frames = [
                    {"choices": [{"index": 0, "delta": {"content": part}}]}
                    for part in (marker, f"-{index}")
                ] + [{"choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}]},
                     {"choices": [], "usage": usage}]
                wire = "".join(f"data: {json.dumps(frame)}\n\n" for frame in frames) + "data: [DONE]\n\n"
                payload = {"protocol": "openai-chat-sse", "sse": wire}
            else:
                payload = {"protocol": "openai-chat", "text": text}
            mirror_tasks.append(asyncio.create_task(mirror(request.headers["traceparent"], index, payload)))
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
                            pytest.fail("Run finished before the second gateway request")
                        await asyncio.sleep(0.05)
                    live = SQLiteResultReader(db)
                    while (await asyncio.to_thread(live.inspection_summary, run_id))["issue_count"] != 1:
                        await asyncio.sleep(0.05)
                assert not run_task.done()
            finally:
                unblock.set()
                try:
                    await asyncio.wait_for(asyncio.gather(*mirror_tasks), timeout=15)
                finally:
                    run = await asyncio.wait_for(run_task, timeout=60)
    assert run.status == "succeeded" and len(judged) == 2
    assert (tmp_path / "report.html").is_file()
    assert 'id="response-inspector"' in (tmp_path / "report.html").read_text()
    assert not list((spool / run_id).glob("**/bodies/*.txt"))
    assert [p.read_text() for p in (spool / run_id).glob("**/review/*.txt")] == [f"{marker}-2"]
    assert not (spool / run_id / "gateway.json").exists()
    for reader in (SQLiteResultReader(db), SQLiteSaver.open_reader(str(db))):
        summary = reader.inspection_summary(run_id)
        assert (summary["issue_count"], summary["review_count"], summary["auto_count"]) == (1, 1, 1)
        assert summary["issue_rate"] == 1
        assert summary["source_coverage"]["saved"] == summary["matched_count"] == 2
        assert {(row["source_request_id"], row["status"], row["attempt_no"])
                for row in reader.inspection_page(run_id)["items"]} == {("gw-1", "issue", 1), ("gw-2", "review", 1)}
    for path in (db, tmp_path / "report.html"):
        data = path.read_bytes()
        assert marker.encode() not in data and b"judge-only-key" not in data


@pytest.mark.parametrize("observation_enabled", [False, True], ids=["attempt-identity", "gateway-trace"])
async def test_cancelling_with_blocked_judge_seals_partial_results_before_workbench_deadline(
    tmp_path, monkeypatch, observation_enabled,
):
    monkeypatch.setenv("DEEPSEEK_API_KEY", "judge-only-key")
    config, directory = load_config(EXAMPLE)
    if not observation_enabled:
        config["observation"] = {"enabled": False}
    pipeline = config["pipeline"]
    run_id = "run-cancel-inspector"
    trial_id = run_id + ":trial-1"
    turn_id = trial_id + ":turn-0-0"
    db, spool = tmp_path / "results.sqlite", tmp_path / "spool"
    pipeline["scheduler"]["settings"].update(max_concurrency=1, stop={"session_count": 2})
    pipeline["saver"]["settings"] = {"path": str(db), "body_store": {"enabled": True, "path": str(spool)}}
    cancellation = CancellationToken()
    second_request, judge_started = asyncio.Event(), asyncio.Event()
    release_target, release_judge = asyncio.Event(), asyncio.Event()
    answer = "answer awaiting the inspector"
    mirror_task = None

    async def judge(request):
        await request.read()
        judge_started.set()
        await release_judge.wait()
        return web.json_response({"choices": [{"finish_reason": "stop", "message": {
            "content": json.dumps({"has_issue": False, "confidence": 0.95})}}]})

    async with aiohttp.ClientSession() as client:
        async def mirror(identity):
            manifest = json.loads((spool / run_id / "gateway.json").read_text())
            async with client.post(manifest["gateway_endpoint"], json={
                "run_id": run_id, "source_request_id": "first", "complete": True, "text": answer, **identity,
            }) as response:
                assert response.status == 200 and (await response.json())["status"] == "saved"

        async def target(request):
            nonlocal mirror_task
            if mirror_task is None:
                identity = ({"traceparent": request.headers["traceparent"]} if observation_enabled else
                            {"trial_id": trial_id, "turn_id": turn_id, "attempt_no": 1})
                mirror_task = asyncio.create_task(mirror(identity))
            else:
                second_request.set()
                await release_target.wait()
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
                    assert mirror_task is not None
                    await mirror_task
                    await judge_started.wait()
                cancellation.cancel("user_cancelled")
                release_target.set()
                done, _ = await asyncio.wait({task}, timeout=GRACE_SECONDS)
                assert task in done, "Inspector prevented a cancelled Run from sealing before the workbench stop deadline"
                assert (await task).status == "cancelled"
            finally:
                release_judge.set()
                release_target.set()
                cancellation.cancel("user_cancelled")
                await asyncio.wait_for(task, timeout=20)
                if mirror_task is not None:
                    await mirror_task

    assert [path.read_text() for path in spool.glob("**/bodies/*.txt")] == [answer]
    assert archive_path(db).is_dir()
    for reader in (SQLiteResultReader(db), SQLiteSaver.open_reader(str(archive_path(db)))):
        assert reader.run_record(run_id).status == "cancelled"
        assert reader.request_page(run_id, scope="attempt", trial_id=trial_id, turn_id=turn_id)["total"] == 1
        summary = reader.inspection_summary(run_id)
        assert summary["worker_state"] == "interrupted"
        assert summary["source_coverage"]["pending"] == 1 and summary["matched_count"] == 0


@pytest.mark.parametrize("enabled", [False, True])
async def test_direct_target_without_gateway_mirror(tmp_path, monkeypatch, enabled):
    from perf_benchmark.plugins.saver.sqlite.archive import read_info

    config, directory = load_config(EXAMPLE)
    pipeline = config["pipeline"]
    config["observation"] = {"enabled": False}
    db, spool = tmp_path / "results.sqlite", tmp_path / "bodies"
    pipeline["scheduler"]["settings"].update(max_concurrency=1, stop={"session_count": 1})
    pipeline["saver"]["settings"] = {"path": str(db)}
    judge_calls = []
    requests = []

    async def target(request):
        requests.append(request.path)
        assert (spool / "direct" / "gateway.json").exists() is enabled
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
            pipeline["saver"]["settings"]["body_store"] = {"enabled": True, "path": str(spool)}
            pipeline["exporter"]["plugins"][0]["settings"]["url"] = str(server.make_url("/judge"))
        else:
            pipeline["exporter"]["plugins"] = []
        run = await Coordinator().execute(config, base_dir=directory, run_id="direct")

    assert run.status == "succeeded" and requests == ["/v1/chat/completions"] and not judge_calls
    assert spool.exists() is enabled
    archive = archive_path(db)
    assert (archive / "summary" / "inspection_counts.parquet").exists() is enabled
    assert (read_info(archive).get("inspection_schema") == 1) is enabled
    for reader in (SQLiteResultReader(db), SQLiteSaver.open_reader(str(db))):
        summary = reader.inspection_summary(run.id)
        assert summary["availability"] == ("no_auto_decisions" if enabled else "disabled")
        assert summary["issue_count"] is None and summary["matched_count"] == 0
        if enabled:
            assert summary["recorded_attempts"] == 1 and summary["source_coverage"]["saved"] == 0
        assert reader.inspection_page(run.id) == {"items": (), "total": 0}
