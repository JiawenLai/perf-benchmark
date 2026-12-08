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


async def _judge(session, settings, config, claim):
    verdict = await inspect_body(session, settings, claim)
    return {
        "id": claim["id"], "lease": claim["lease"], **verdict, "threshold": settings.confidence,
        "modelid": settings.modelid, "config_id": config["config_id"],
        "inspector_version": config["inspector_version"],
        "inspected_at": datetime.now(timezone.utc).isoformat(),
        "delete_after_inspection": settings.delete_after_inspection,
    }


async def _consume(session, endpoint, settings):
    # A single poller requests only free slots. Each Judge finishes independently.
    lease_seconds = math.ceil((settings.max_retries + 1) * (settings.timeout_seconds + 2) + 30)
    config = settings.inspection_config()
    active = set()
    try:
        while True:
            limit = settings.concurrency - len(active)
            if limit:
                async with session.post(endpoint + "/claim", json={"lease_seconds": lease_seconds, "limit": limit},
                                        allow_redirects=False) as response:
                    if response.status != 200:
                        raise RuntimeError("body claim failed")
                    claims = await response.json()
                if not isinstance(claims, list) or len(claims) > limit:
                    raise RuntimeError("invalid body claim batch")
                active.update(asyncio.create_task(_judge(session, settings, config, claim)) for claim in claims)
                # A byte-limited batch may have filled only some of the available slots.
                refill = bool(claims) and len(active) < settings.concurrency
                del claims
                if refill and not any(task.done() for task in active):
                    continue
            if not active:
                await asyncio.sleep(0.2)
                continue
            timeout = None if len(active) == settings.concurrency else 0.2
            done, _ = await asyncio.wait(active, timeout=timeout, return_when=asyncio.FIRST_COMPLETED)
            messages = [task.result() for task in done]
            active.difference_update(done)
            for start in range(0, len(messages), 16):
                async with session.post(endpoint + "/verdict", json={"items": messages[start:start + 16]},
                                        allow_redirects=False) as response:
                    if response.status != 200:
                        raise RuntimeError("body verdict handoff failed")
    finally:
        for task in active:
            task.cancel()
        await asyncio.gather(*active, return_exceptions=True)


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
        tasks = [asyncio.create_task(_consume(session, config["endpoint"], settings)),
                 asyncio.create_task(stop.wait())]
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
