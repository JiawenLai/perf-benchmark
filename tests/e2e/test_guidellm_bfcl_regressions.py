import asyncio
import json
from pathlib import Path

from aiohttp import web
from aiohttp.test_utils import TestServer
import pytest

from perf_benchmark.pipeline.coordinator import Coordinator
from perf_benchmark.pipeline.preparation import cache as preparation_cache
from perf_benchmark.plugins.saver.sqlite import SQLiteResultReader, archive
from tests.e2e.test_normalization_plugins import _config, _write


@pytest.fixture(autouse=True)
def isolate_artifacts(tmp_path, monkeypatch):
    for module, name, directory in (
        (preparation_cache, "cache_root", "prepared"),
        (archive, "_sealing_root", "sealing"),
    ):
        path = tmp_path / directory
        path.mkdir()
        monkeypatch.setattr(module, name, lambda path=path: path)


def _response():
    return web.json_response({
        "choices": [{"message": {"role": "assistant", "content": "ok"}, "finish_reason": "stop"}],
        "usage": {"prompt_tokens": 5, "completion_tokens": 2, "total_tokens": 7},
    })


async def test_bfcl_fixture_sends_openai_schema_through_native_executor(tmp_path):
    record = json.loads((Path(__file__).parents[2] / "examples/data/bfcl-simple.jsonl").read_text())
    record["function"][0]["parameters"]["properties"]["weights"] = {
        "type": "list", "items": {"type": "float"},
    }
    requests = []

    async def complete(request):
        body = await request.json()
        requests.append(body)
        schema = body["tools"][0]["function"]["parameters"]
        if schema["type"] != "object" or schema["properties"]["weights"] != {
            "type": "array", "items": {"type": "number"},
        }:
            return web.json_response({"error": {"message": "invalid tool schema"}}, status=400)
        return _response()

    app = web.Application()
    app.router.add_post("/v1/chat/completions", complete)
    async with TestServer(app) as server:
        source, database = tmp_path / "bfcl.jsonl", tmp_path / "bfcl.sqlite"
        _write(source, record)
        config = _config(source, "bfcl", {"subset": "simple"}, str(server.make_url("/")).rstrip("/"), database)
        config["pipeline"]["selector"] = {"plugin": "all", "settings": {}}
        config["pipeline"]["executor"]["settings"]["stream"] = False
        run = await Coordinator().execute(config, base_dir=tmp_path)
    assert run.status == "succeeded"
    assert len(requests) == 1
    reader = SQLiteResultReader(database)
    assert [row["status"] for row in reader.iter_turn_records(run.id)] == ["succeeded"]


@pytest.mark.parametrize("all_failed", [False, True])
async def test_guidellm_sweep_consumes_persisted_successful_rates_and_keeps_failures(tmp_path, all_failed):
    requests = []

    async def complete(request):
        requests.append(await request.json())
        index = len(requests)
        await asyncio.sleep(0.02)
        if all_failed or index % 2 == 0:
            return web.json_response({"error": {"message": "service failure"}}, status=500)
        return _response()

    app = web.Application()
    app.router.add_post("/v1/chat/completions", complete)
    source, database = tmp_path / "input.jsonl", tmp_path / "result.sqlite"
    _write(source, {"id": "q1", "question": "Question", "answer": "Reference", "input_tokens": 3, "output_tokens": 2})
    async with TestServer(app) as server:
        config = _config(source, "gsm8k", {}, str(server.make_url("/")).rstrip("/"), database)
        config["pipeline"]["selector"] = {"plugin": "all", "settings": {}}
        config["pipeline"]["executor"]["settings"]["stream"] = False
        config["pipeline"]["scheduler"] = {"plugin": "single-turn-open-loop", "settings": {
            "request_rate": 0.001, "max_pending_requests": 8, "max_concurrency": 2,
            "stop": {"session_count": 3}, "on_exhausted": "cycle",
            "sweep": {"kind": "guidellm", "sweep_size": 3, "strategy_type": "constant", "rampup_duration": 0},
        }}
        if all_failed:
            with pytest.raises(RuntimeError, match="Were there any successful requests"):
                await asyncio.wait_for(Coordinator().execute(config, base_dir=tmp_path), 10)
        else:
            run = await asyncio.wait_for(Coordinator().execute(config, base_dir=tmp_path), 10)
            assert run.status == "failed"
    reader = SQLiteResultReader(database)
    run_id, = reader.run_ids()
    trials = reader.trials(run_id)
    assert len(trials) == (2 if all_failed else 3)
    rates = [reader.metric_points(run_id, scope="trial", scope_id=trial["trial_id"],
                                  window="overall", names=("workload_rps",))["workload_rps"]["statistics"]["value"]
             for trial in trials]
    if all_failed:
        assert rates == [0.0, 0.0]
        assert len(requests) == 6
    else:
        assert rates[0] > 0 and rates[1] > 0
        assert trials[2]["load_profile"]["target_request_rate"] == rates[1]
        assert len(requests) == 9
    assert all(trial["status"] == "failed" for trial in trials)
    assert all(trial["load_profile"]["target_request_rate"] is None for trial in trials[:2])
    turns = list(reader.iter_turn_records(run_id))
    assert len(turns) == len(requests)
    assert sum(row["status"] == "failed" for row in turns) == (len(requests) if all_failed else 4)
