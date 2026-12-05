"""Consume bounded leases from the Saver. The parent's private pipe owns our lifetime."""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
import json
import math
import os
import sys
import threading

import aiohttp

from .judge import inspect_body
from .settings import InspectorSettings


async def _consume(session, endpoint, settings, config):
    # Lease covers all judge timeouts, retry backoff, and the result handoff.
    lease_seconds = math.ceil((settings.max_retries + 1) * (settings.timeout_seconds + 2) + 30)
    while True:
        async with session.post(endpoint + "/claim", json={"lease_seconds": lease_seconds},
                                allow_redirects=False) as response:
            if response.status != 200:
                raise RuntimeError("body claim failed")
            claim = await response.json()
        if claim is None:
            await asyncio.sleep(0.2)
            continue
        verdict = await inspect_body(session, settings, claim)
        message = {
            "id": claim["id"], "lease": claim["lease"], **verdict, "threshold": settings.confidence,
            "modelid": settings.modelid, "config_id": config["config_id"],
            "inspector_version": config["inspector_version"],
            "inspected_at": datetime.now(timezone.utc).isoformat(),
            "delete_after_inspection": settings.delete_after_inspection,
        }
        del claim
        async with session.post(endpoint + "/verdict", json=message, allow_redirects=False) as response:
            if not (200 <= response.status < 300 or response.status == 409):
                raise RuntimeError("body verdict handoff failed")


async def _main(config):
    settings = InspectorSettings(**config["settings"])
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()

    def watch_parent():
        os.read(sys.stdin.fileno(), 1)
        loop.call_soon_threadsafe(stop.set)

    threading.Thread(target=watch_parent, daemon=True).start()
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=10),
                                    cookie_jar=aiohttp.DummyCookieJar()) as session:
        workers = [asyncio.create_task(_consume(session, config["endpoint"], settings,
                                                 settings.inspection_config()))
                   for _ in range(settings.concurrency)]
        stop_task = asyncio.create_task(stop.wait())
        tasks = [*workers, stop_task]
        try:
            print("ready", flush=True)
            done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            for task in done:
                task.result()
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)


if __name__ == "__main__":
    try:
        asyncio.run(_main(json.loads(sys.stdin.buffer.readline())))
    except Exception:
        # HTTP exception messages can include bodies, tokens and endpoint capabilities.
        sys.exit(1)
