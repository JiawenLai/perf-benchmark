import asyncio
import json

import pytest
from aiohttp import web

from perf_benchmark.plugins.exporter.response_inspector import ResponseInspector, parse_settings
from perf_benchmark.plugins.exporter.response_inspector.judge import classify
from perf_benchmark.plugins.exporter.response_inspector.settings import resolve_api_key


RAW = {"url": "https://judge.example/v1/chat/completions", "modelid": "judge-a", "apikey": "fake-test-key"}


@pytest.mark.parametrize("issue", [False, True])
@pytest.mark.parametrize("score", [0, 0.7999, 0.8, 0.8001, 1])
def test_threshold_is_strict_and_keeps_raw_boolean(issue, score):
    result = classify(json.dumps({"confidence": score, "has_issue": issue}), 0.8)
    assert result["status"] == ("review" if score <= 0.8 else "issue" if issue else "pass")
    assert result["has_issue"] is issue
    assert result["confidence"] == score


@pytest.mark.parametrize("invalid", [
    " ", "[]", "42", "null", "{", '{"has_issue":true}', '{"has_issue":0,"confidence":1}',
    '{"has_issue":"false","confidence":1}', '{"has_issue":true,"confidence":"0.9"}',
    '{"has_issue":true,"confidence":true}', '{"has_issue":true,"confidence":2}',
    '{"has_issue":true,"confidence":-0.1}', '{"has_issue":true,"confidence":NaN}',
    '{"has_issue":true,"confidence":Infinity}', '{"has_issue":true,"confidence":1,"other":1}',
    '{"has_issue":false,"has_issue":true,"confidence":1}', '{"has_issue":true,"confidence":1e400}',
    '{"has_issue":true,"confidence":1.0000000000000000001}', '{"has_issue":true,"confidence":-1e-999}',
])
def test_invalid_verdict_goes_to_review_as_error(invalid):
    result = classify(invalid, 0.8)
    assert result["status"] == "error"
    assert result["reason"]
    assert result["has_issue"] is None and result["confidence"] is None


@pytest.mark.parametrize(("key", "value"), [
    ("confidence", -0.1), ("confidence", 2), ("confidence", float("nan")), ("confidence", True),
    ("url", "file:///tmp"), ("url", "http://a:b@example.com"), ("modelid", ""),
    ("url", "https://judge.example/v1/chat?key=secret"),
    ("delete_after_inspection", "yes"), ("concurrency", 0), ("timeout_seconds", float("inf")),
    ("apikey", ""), ("unknown", 2),
])
def test_settings_are_strict(key, value):
    with pytest.raises(ValueError):
        parse_settings({**RAW, key: value})


def test_score_rounding_across_threshold_goes_to_review_with_explicit_reason():
    result = classify('{"has_issue":true,"confidence":0.80000000000000000001}', 0.8)
    assert result == {"status": "error", "reason": "confidence_precision_unavailable",
                      "has_issue": None, "confidence": None}


def test_settings_identity_and_env(monkeypatch):
    monkeypatch.delenv("EXAMPLE_JUDGE_KEY", raising=False)
    with pytest.raises(ValueError, match="EXAMPLE_JUDGE_KEY"):
        resolve_api_key(parse_settings({**RAW, "apikey": "${EXAMPLE_JUDGE_KEY}"}))
    monkeypatch.setenv("EXAMPLE_JUDGE_KEY", "resolved-secret")
    settings = parse_settings({**RAW, "apikey": "${EXAMPLE_JUDGE_KEY}"})
    assert resolve_api_key(settings) == "resolved-secret"
    assert settings.confidence == 0.8
    assert "resolved-secret" not in repr(settings)
    config = ResponseInspector(settings).inspection_config()
    assert "resolved-secret" not in json.dumps(config)
    assert config == ResponseInspector(parse_settings(RAW)).inspection_config()
    assert config["config_id"] != ResponseInspector(parse_settings({**RAW, "modelid": "another"})).inspection_config()["config_id"]


@pytest.mark.parametrize(("url_path", "model", "key", "threshold", "expected"), [
    ("/v1/judge", "judge-a", "fake-test-key", 0.9, "review"),
    ("/v2/check", "judge-b", "second-test-key", 0.8, "issue"),
])
async def test_worker_calls_judge_off_process_and_reports_without_body(url_path, model, key, threshold, expected):
    from aiohttp.test_utils import TestServer

    claims = [
        {"id": "retry", "lease": "a", "complete": True, "text": "original response"},
        {"id": "cancelled", "lease": "b", "complete": False, "text": "partial", "reason": "truncated"},
        {"id": "empty", "lease": "c", "complete": True, "text": "", "reason": "empty_text"},
    ]
    completed = asyncio.Event()
    received = []
    judged = []

    async def claim(request):
        assert "Authorization" not in request.headers
        assert (await request.json())["limit"] == 1
        return web.json_response([claims.pop(0)] if claims else [])

    async def verdict(request):
        assert "Authorization" not in request.headers
        received.extend((await request.json())["items"])
        if len(received) == 3:
            completed.set()
        return web.json_response({})

    async def judge(request):
        judged.append((request.headers["Authorization"], await request.json()))
        if len(judged) == 1:
            return web.Response(status=503)
        return web.json_response({"choices": [{"finish_reason": "stop", "message": {
            "content": '{"has_issue":true,"confidence":0.85}'}}]})

    app = web.Application()
    app.router.add_post("/claim", claim)
    app.router.add_post("/verdict", verdict)
    app.router.add_post(url_path, judge)
    async with TestServer(app) as server:
        plugin = ResponseInspector(parse_settings({
            "modelid": model, "apikey": key, "url": str(server.make_url(url_path)), "confidence": threshold,
            "delete_after_inspection": True, "concurrency": 1,
        }))
        handle = await plugin.start_inspection(str(server.make_url("")).rstrip("/"))
        try:
            await asyncio.wait_for(completed.wait(), 10)
        finally:
            await handle.close()
        await handle.close()
        assert handle.process.returncode is not None
        assert (await plugin.export("offline", None, None)).outputs == ()

    assert [r["status"] for r in received] == [expected, "incomplete", "not_applicable"]
    assert received[0]["confidence"] == 0.85 and received[0]["threshold"] == threshold
    assert all(r["modelid"] == model and r["delete_after_inspection"] for r in received)
    assert all("text" not in r and "apikey" not in r for r in received)
    assert len(judged) == 2
    auth, body = judged[-1]
    assert auth == "Bearer " + key and body["model"] == model
    assert body["response_format"] == {"type": "json_object"} and body["max_tokens"] > 0
    assert body["messages"][1] == {"role": "user", "content": "original response"}
    assert "0.94" in body["messages"][0]["content"]
    assert '"has_issue":false' in body["messages"][0]["content"]
    assert body["temperature"] == 0


async def test_stopping_worker_cancels_inflight_judge_and_reaps_child():
    from aiohttp.test_utils import TestServer

    started = asyncio.Event()
    release = asyncio.Event()

    async def claim(request):
        return web.json_response([{"id": "1", "lease": "A", "text": "sample", "complete": True}])

    async def slow_judge(request):
        started.set()
        await release.wait()
        return web.Response(status=429)

    app = web.Application()
    app.router.add_post("/claim", claim)
    app.router.add_post("/judge", slow_judge)
    async with TestServer(app) as server:
        plugin = ResponseInspector(parse_settings({**RAW, "url": str(server.make_url("/judge"))}))
        handle = await plugin.start_inspection(str(server.make_url("")).rstrip("/"))
        try:
            await asyncio.wait_for(started.wait(), 5)
            await asyncio.wait_for(handle.close(), 3)
            assert handle.process.returncode == 0
        finally:
            release.set()
            await handle.close()


async def test_worker_crash_is_observable_and_reaped():
    from aiohttp.test_utils import TestServer

    async def empty(request):
        return web.json_response([])

    app = web.Application()
    app.router.add_post("/claim", empty)
    async with TestServer(app) as server:
        plugin = ResponseInspector(parse_settings(RAW))
        handle = await plugin.start_inspection(str(server.make_url("")).rstrip("/"))
        handle.process.kill()
        await asyncio.wait_for(handle.process.wait(), 3)
        with pytest.raises(RuntimeError, match="exited"):
            handle.check_health()
        with pytest.raises(RuntimeError, match="exited"):
            await handle.close()


async def test_worker_uses_free_slots_without_waiting_for_slowest_judge():
    from aiohttp.test_utils import TestServer

    pending = ["slow", "fast", "third"]
    limits, completed = [], []
    release, finished = asyncio.Event(), asyncio.Event()

    async def claim(request):
        limit = (await request.json())["limit"]
        limits.append(limit)
        tasks = [{"id": name, "lease": name, "complete": True, "text": name}
                 for name in pending[:limit]]
        del pending[:limit]
        return web.json_response(tasks)

    async def judge(request):
        name = (await request.json())["messages"][1]["content"]
        if name == "slow":
            await release.wait()
        return web.json_response({"choices": [{"finish_reason": "stop", "message": {
            "content": '{"has_issue":false,"confidence":0.98}'}}]})

    async def verdict(request):
        completed.extend(row["id"] for row in (await request.json())["items"])
        if "third" in completed:
            finished.set()
        return web.json_response({})

    app = web.Application()
    app.router.add_post("/claim", claim)
    app.router.add_post("/judge", judge)
    app.router.add_post("/verdict", verdict)
    async with TestServer(app) as server:
        plugin = ResponseInspector(parse_settings({**RAW, "concurrency": 2, "url": str(server.make_url("/judge"))}))
        handle = await plugin.start_inspection(str(server.make_url("")).rstrip("/"))
        try:
            await asyncio.wait_for(finished.wait(), 4)
            assert completed == ["fast", "third"]
            assert limits[:2] == [2, 1]
        finally:
            release.set()
            await handle.close()
