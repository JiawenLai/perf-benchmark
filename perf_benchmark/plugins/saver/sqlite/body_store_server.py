"""Private loopback service for the Saver and Inspector processes."""

import asyncio
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import secrets
import sqlite3
import sys

from aiohttp import web
import orjson

from .body_store_index import BodyIndex


def reply(value, status=200):
    return web.Response(body=orjson.dumps(value), content_type="application/json", status=status)


async def serve(config):
    os.umask(0o077)
    settings = config["settings"]
    directory = Path(config["directory"])
    run_id = config["run_id"]
    loop = asyncio.get_running_loop()
    owner = ThreadPoolExecutor(max_workers=1, thread_name_prefix="body-index")
    async def run(fn, *args):
        return await loop.run_in_executor(owner, fn, *args)

    def admit(data):
        return index.accept(orjson.loads(data))

    active = 0
    accepting = True
    idle = asyncio.Event()
    idle.set()
    # Invalid and over-capacity requests share fixed-size counters even if callers flood the listener.
    counters = {"rejected_capacity": 0, "invalid": 0, "io_error": 0}
    async def flush_counts():
        for key, value in counters.items():
            if value:
                counters[key] -= value
                try:
                    await run(index.count, key, value)
                except Exception:
                    counters[key] += value
                    raise

    @web.middleware
    async def errors(request, handler):
        try:
            return await handler(request)
        except (ValueError, TypeError, KeyError, web.HTTPRequestEntityTooLarge):
            counters["invalid"] += 1
            return reply({"status": "invalid"}, 400)
        except (OSError, sqlite3.Error):
            counters["io_error"] += 1
            return reply({"status": "storage_error"}, 503)

    async def save(request):
        nonlocal active
        if not accepting:
            return reply({"status": "intake_stopped"})
        if request.headers.get("Content-Encoding", "identity") != "identity":
            return reply({"status": "unsupported_encoding"}, 415)
        size = request.content_length
        if size is None:
            return reply({"status": "content_length_required"}, 411)
        if size > wire_limit or active >= settings["queue_records"]:
            counters["rejected_capacity"] += 1
            return reply({"status": "capacity"})
        active += 1
        idle.clear()
        try:
            async with asyncio.timeout(15):
                data = await request.read()
            return reply(await run(admit, data))
        except TimeoutError:
            counters["invalid"] += 1
            return reply({"status": "read_timeout"}, 408)
        finally:
            active -= 1
            if active == 0:
                idle.set()

    async def control(request):
        nonlocal accepting
        route = request.match_info["action"]
        data = orjson.loads(await request.read())
        if not isinstance(data, dict):
            raise ValueError("control input must be an object")
        if route == "claim":
            return reply(await run(index.claim, data["lease_seconds"], data["limit"]))
        if route == "verdict":
            return reply({"stale": await run(index.stage, data["items"])})
        elif route == "verdicts":
            return reply(await run(index.verdicts, data["limit"]))
        elif route == "acknowledge":
            await run(index.acknowledge, data["ids"])
        elif route == "diagnostics":
            await flush_counts()
            return reply(await run(index.diagnostics))
        elif route == "pending":
            return reply(await run(index.pending))
        elif route == "stop_intake":
            accepting = False
            await idle.wait()
            await flush_counts()
        else:
            raise web.HTTPNotFound()
        return reply({})

    index = await run(BodyIndex, directory, run_id, settings)
    # JSON escaping may expand one byte to six. BodyIndex enforces the UTF-8 budget.
    wire_limit = 6 * settings["max_body_bytes"] + 65536
    private = web.Application(middlewares=[errors], client_max_size=max(128 << 10, wire_limit + 1))
    prefix = "/" + secrets.token_urlsafe(32)
    private.router.add_post(prefix + "/save", save)
    private.router.add_post(prefix + "/{action}", control)
    private_runner = web.AppRunner(private, access_log=None, auto_decompress=False)
    flush_task = None
    async def periodic_counts():
        while True:
            await asyncio.sleep(1)
            await flush_counts()

    try:
        await private_runner.setup()
        await web.TCPSite(private_runner, "127.0.0.1", 0).start()
        endpoint = f"http://127.0.0.1:{private_runner.addresses[0][1]}{prefix}"
        print(json.dumps({"endpoint": endpoint}), flush=True)
        flush_task = asyncio.create_task(periodic_counts())
        await asyncio.to_thread(sys.stdin.buffer.read, 1)
    finally:
        accepting = False
        if flush_task:
            flush_task.cancel()
            await asyncio.gather(flush_task, return_exceptions=True)
        await private_runner.cleanup()
        try:
            await flush_counts()
        finally:
            await run(index.close)
            owner.shutdown()


if __name__ == "__main__":
    asyncio.run(serve(json.loads(sys.stdin.buffer.readline())))
