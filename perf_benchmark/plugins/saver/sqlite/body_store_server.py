"""Child entry point. Only the gateway listener accepts response bodies."""

import asyncio
from concurrent.futures import ThreadPoolExecutor
import hmac
import ipaddress
import json
import os
from pathlib import Path
import secrets
import sqlite3
import sys

from aiohttp import web
import orjson

from .body_store_index import BodyIndex, StaleLease
from .body_store_mirror import decode_mirror


def reply(value, status=200):
    return web.Response(body=orjson.dumps(value), content_type="application/json", status=status)


async def serve(config):
    os.umask(0o077)
    settings = config["settings"]
    directory = Path(config["directory"])
    run_id = config["run_id"]
    loop = asyncio.get_running_loop()
    token_env = settings["gateway_token_env"]
    gateway_token = os.environ[token_env].encode() if token_env else None
    owner = ThreadPoolExecutor(max_workers=1, thread_name_prefix="body-index")
    async def run(fn, *args):
        return await loop.run_in_executor(owner, fn, *args)

    def admit(data):
        return index.accept(decode_mirror(orjson.loads(data), run_id))

    active = used = 0
    peak_active: int = 0
    peak_used: int = 0
    accepting = True
    idle = asyncio.Event()
    idle.set()
    # Invalid and over-capacity requests share fixed-size counters even if callers flood the listener.
    counters = {"rejected_capacity": 0, "invalid": 0, "io_error": 0}
    async def flush_counts():
        nonlocal peak_active, peak_used
        if peak_active > 0:
            records, size = peak_active, peak_used
            peak_active = peak_used = 0
            try:
                await run(index.record_queue_peaks, records, size)
            except Exception:
                peak_active, peak_used = max(peak_active, records), max(peak_used, size)
                raise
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
        except StaleLease:
            return reply({"status": "stale_lease"}, 409)
        except (ValueError, TypeError, KeyError, web.HTTPRequestEntityTooLarge):
            counters["invalid"] += 1
            return reply({"status": "invalid"}, 400)
        except (OSError, sqlite3.Error):
            counters["io_error"] += 1
            return reply({"status": "storage_error"}, 503)

    async def mirror(request):
        nonlocal active, used, peak_active, peak_used
        if gateway_token is not None and not hmac.compare_digest(
                request.headers.get("Authorization", "").encode(), b"Bearer " + gateway_token):
            return reply({"status": "unauthorized"}, 401)
        if not accepting:
            return reply({"status": "intake_stopped"}, 409)
        if request.headers.get("Content-Encoding", "identity") != "identity":
            return reply({"status": "unsupported_encoding"}, 415)
        size = request.content_length
        if size is None:
            return reply({"status": "content_length_required"}, 411)
        if size > wire_limit or active >= settings["queue_records"] or used + size > settings["queue_bytes"]:
            counters["rejected_capacity"] += 1
            return reply({"status": "capacity"}, 429)
        active += 1
        used += size
        peak_active, peak_used = max(peak_active, active), max(peak_used, used)
        idle.clear()
        try:
            async with asyncio.timeout(15):
                data = await request.read()
            result = await run(admit, data)
            return reply(result, {"capacity": 429, "conflict": 409}.get(result["status"], 200))
        except TimeoutError:
            counters["invalid"] += 1
            return reply({"status": "read_timeout"}, 408)
        finally:
            active -= 1
            used -= size
            if active == 0:
                idle.set()

    async def control(request):
        nonlocal accepting
        route = request.match_info["action"]
        data = orjson.loads(await request.read())
        if not isinstance(data, dict):
            raise ValueError("control input must be an object")
        if route == "claim":
            return reply(await run(index.claim, data.get("lease_seconds", 300)))
        if route == "verdict":
            await run(index.stage, data)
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

    index = await run(BodyIndex, directory / ".spool", run_id, settings)
    wire_limit = min(settings["queue_bytes"], 8 * settings["max_body_bytes"] + 65536)
    gateway = web.Application(middlewares=[errors], client_max_size=wire_limit + 1)
    gateway.router.add_post("/mirror", mirror)
    private = web.Application(middlewares=[errors], client_max_size=128 << 10)
    prefix = "/" + secrets.token_urlsafe(32)
    private.router.add_post(prefix + "/{action}", control)
    gateway_runner = web.AppRunner(gateway, access_log=None, auto_decompress=False)
    private_runner = web.AppRunner(private, access_log=None, auto_decompress=False)
    manifest = directory / "gateway.json"
    flush_task = None
    async def periodic_counts():
        while True:
            await asyncio.sleep(1)
            await flush_counts()

    try:
        await gateway_runner.setup()
        await private_runner.setup()
        host = settings["gateway_host"]
        await web.TCPSite(gateway_runner, host, settings["gateway_port"]).start()
        await web.TCPSite(private_runner, "127.0.0.1", 0).start()
        endpoint = f"http://127.0.0.1:{private_runner.addresses[0][1]}{prefix}"
        display_host = f"[{host}]" if ipaddress.ip_address(host).version == 6 else host
        gateway_endpoint = f"http://{display_host}:{gateway_runner.addresses[0][1]}/mirror"
        tmp = manifest.with_suffix(".tmp")
        tmp.write_bytes(orjson.dumps({"run_id": run_id, "gateway_endpoint": gateway_endpoint}))
        tmp.replace(manifest)
        print(json.dumps({"endpoint": endpoint, "gateway_endpoint": gateway_endpoint}), flush=True)
        flush_task = asyncio.create_task(periodic_counts())
        await asyncio.to_thread(sys.stdin.buffer.read, 1)
    finally:
        accepting = False
        if flush_task:
            flush_task.cancel()
            await asyncio.gather(flush_task, return_exceptions=True)
        await gateway_runner.cleanup()
        await private_runner.cleanup()
        manifest.unlink(missing_ok=True)
        try:
            await flush_counts()
        finally:
            await run(index.close)
            owner.shutdown()


if __name__ == "__main__":
    asyncio.run(serve(json.loads(sys.stdin.buffer.readline())))
