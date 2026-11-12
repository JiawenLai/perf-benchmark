import asyncio
import socket
from threading import Event
from time import perf_counter_ns
from types import SimpleNamespace

from aiohttp import web
from aiohttp.test_utils import TestServer
import pytest

from perf_benchmark.app.main import execute_config
from perf_benchmark.app.preparation import ApplicationPreparation
from perf_benchmark.integrations.prefix_cache_observation import (
    HTTP_FAILED,
    NOT_CONFIGURED,
    PrefixCacheSettings,
    capture_target_baseline,
    discard_prefix_cache,
    finish_prefix_cache,
)
from perf_benchmark.runtime.cancellation import CancellationToken


@pytest.mark.parametrize(("settings", "message"), [
    ({"targets": []}, r"application\.prefix_cache\.targets must be a non-empty list"),
    ({"targets": [{"name": "one", "url": "http://a/metrics"},
                  {"name": "one", "url": "http://b/metrics"}]}, r"target names must be unique"),
    ({"targets": [{"name": "one", "url": "http://a/metrics"},
                  {"name": "two", "url": "http://a/metrics"}]}, r"target URLs must be unique"),
    ({"targets": [{"name": "one", "url": "http://a/metrics"},
                  {"name": "two", "url": "http://A:80/unused/../%6detrics"}]}, r"target URLs must be unique"),
    ({"targets": [{"name": "one", "url": "http://user:secret@a/metrics"}]}, r"target URL must be"),
    ({"targets": [{"name": "one", "url": "http://a/metrics?token=secret"}]}, r"target URL must be"),
    ({"targets": [{"name": "one", "url": "http://a/metrics"}], "timeout_seconds": 0},
     r"application\.prefix_cache\.timeout_seconds must be finite and positive"),
])
async def test_invalid_prefix_cache_targets_fail_before_starting_run(tmp_path, settings, message):
    with pytest.raises(ValueError, match=message) as error:
        await execute_config({"application": {"prefix_cache": settings}}, tmp_path)
    assert "secret" not in str(error.value)


async def test_scrape_timeout_bounds_the_entire_response():
    async def metrics(request):
        response = web.StreamResponse()
        await response.prepare(request)
        try:
            for _ in range(100):
                await response.write(b"# comment\n")
                await asyncio.sleep(0.02)
        except ConnectionResetError:
            pass
        return response

    app = web.Application()
    app.router.add_get("/metrics", metrics)
    trial_id = "slow-prefix-cache-scrape"
    async with TestServer(app) as server:
        settings = PrefixCacheSettings.parse({"targets": [
            {"name": "slow", "url": str(server.make_url("/metrics"))},
        ], "timeout_seconds": 0.05})
        try:
            await asyncio.wait_for(capture_target_baseline(trial_id, settings), timeout=1)
            result = await asyncio.to_thread(finish_prefix_cache, trial_id, perf_counter_ns())
        finally:
            discard_prefix_cache(trial_id)
    assert result.reason == HTTP_FAILED
    assert result.diagnostics["coverage"]["local"] == {"observed": 0, "expected": 1}


async def test_cancelling_during_baseline_does_not_register_a_watch():
    started = asyncio.Event()
    release = asyncio.Event()

    async def metrics(_request):
        started.set()
        await release.wait()
        return web.Response(text="")

    app = web.Application()
    app.router.add_get("/metrics", metrics)
    trial = SimpleNamespace(id="cancelled-prefix-cache-scrape")
    cancellation = CancellationToken()
    async with TestServer(app) as server:
        settings = PrefixCacheSettings.parse({"targets": [
            {"name": "blocked", "url": str(server.make_url("/metrics"))},
        ]})
        preparation = ApplicationPreparation(None, {"status": "unverified"}, settings)
        task = asyncio.create_task(preparation.prepare(trial, cancellation, None, None))
        try:
            await asyncio.wait_for(started.wait(), timeout=1)
            cancellation.cancel("user_cancelled")
            done, _ = await asyncio.wait({task}, timeout=1)
            assert task in done
            with pytest.raises(asyncio.CancelledError):
                await task
            assert finish_prefix_cache(trial.id, perf_counter_ns()).reason == NOT_CONFIGURED
        finally:
            release.set()
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
            preparation.close()


async def test_final_scrape_does_not_wait_for_timed_out_dns_to_finish(monkeypatch):
    lookup = socket.getaddrinfo
    stall = Event()
    release = Event()

    def resolve(host, *args, **kwargs):
        if host == "cache-test.invalid":
            if stall.is_set():
                release.wait(3)
            host = "127.0.0.1"
        return lookup(host, *args, **kwargs)

    async def metrics(_request):
        return web.Response(text="")

    monkeypatch.setattr(socket, "getaddrinfo", resolve)
    app = web.Application()
    app.router.add_get("/metrics", metrics)
    trial_id = "timed-out-dns"
    async with TestServer(app) as server:
        settings = PrefixCacheSettings.parse({"targets": [
            {"name": "dns", "url": f"http://cache-test.invalid:{server.port}/metrics"},
        ], "timeout_seconds": 0.1})
        await capture_target_baseline(trial_id, settings)
        stall.set()
        task = asyncio.create_task(asyncio.to_thread(finish_prefix_cache, trial_id, perf_counter_ns()))
        try:
            result = await asyncio.wait_for(asyncio.shield(task), timeout=1)
        finally:
            release.set()
            await task
            discard_prefix_cache(trial_id)
    assert result.reason == HTTP_FAILED
