"""Parent process handle for the optional SQLite Saver response body service."""

import asyncio
from collections.abc import Mapping
import ipaddress
import json
import os
from pathlib import Path
import re
import sys
from typing import Any

import aiohttp
from perf_benchmark.core.launch_environment import credential


_DEFAULTS = {
    "enabled": False, "path": "response-bodies", "gateway_host": "127.0.0.1", "gateway_port": 0,
    "gateway_token_env": None, "gateway_grace_seconds": 1.0, "max_bytes": 1 << 30, "max_files": 100_000,
    "max_body_bytes": 2 << 20, "queue_bytes": 32 << 20, "queue_records": 32,
    "review_max_bytes": 256 << 20,
}


def parse_body_settings(value) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        raise ValueError("sqlite body_store must be a mapping")
    unknown = set(value) - set(_DEFAULTS)
    if unknown:
        raise ValueError(f"unknown sqlite body_store setting: {sorted(unknown)[0]}")
    result: dict[str, Any] = {**_DEFAULTS, **value}
    if type(result["enabled"]) is not bool:
        raise ValueError("body_store.enabled must be a boolean")
    if not isinstance(result["path"], str) or not result["path"].strip():
        raise ValueError("body_store.path must be a directory")
    for name in ("max_bytes", "max_files", "max_body_bytes", "queue_bytes", "queue_records", "review_max_bytes"):
        if type(result[name]) is not int or not 1 <= result[name] <= 2**63-1:
            raise ValueError(f"body_store.{name} must be a positive integer")
    if result["max_bytes"] < 512 << 10:
        raise ValueError("body_store.max_bytes must allow at least 512 KiB for the durable index and journal")
    port = result["gateway_port"]
    if type(port) is not int or not 0 <= port <= 65535:
        raise ValueError("invalid body_store.gateway_port")
    grace = result["gateway_grace_seconds"]
    if type(grace) not in (int, float) or not 0 <= grace <= 86400:
        raise ValueError("body_store.gateway_grace_seconds must be between 0 and 86400")
    if not isinstance(result["gateway_host"], str):
        raise ValueError("body_store.gateway_host must be an IP address")
    try:
        host = ipaddress.ip_address(result["gateway_host"])
    except ValueError as exc:
        raise ValueError("body_store.gateway_host must be an IP address") from exc
    env = result["gateway_token_env"]
    if env is not None and (not isinstance(env, str) or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", env)):
        raise ValueError("invalid body_store.gateway_token_env")
    if not host.is_loopback and env is None:
        raise ValueError("body_store.gateway_token_env required for a remote gateway listener")
    if result["enabled"] and env and not os.environ.get(env):
        raise ValueError(f"missing gateway credential environment variable {env}")
    return result


class BodyStoreHandle:
    def __init__(self, process, endpoint, gateway_endpoint, gateway_grace_seconds):
        self.process = process
        self.endpoint = endpoint
        self.gateway_endpoint = gateway_endpoint
        self.gateway_grace_seconds = gateway_grace_seconds
        self.client = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=15))

    @classmethod
    async def start(cls, run_id, directory, settings):
        if not isinstance(run_id, str) or not re.fullmatch(r"[\w.-]{1,256}", run_id) or run_id in {".", ".."}:
            raise ValueError("invalid run_id for body store")
        env_names = {"PATH", "PYTHONPATH", "SYSTEMROOT", "TEMP", "TMP", "TMPDIR", "LANG", "LC_ALL",
                     "LC_CTYPE", "LD_LIBRARY_PATH", "DYLD_LIBRARY_PATH"}
        child_env = {name: os.environ[name] for name in env_names if name in os.environ}
        worker_settings = dict(settings)
        if token_name := settings["gateway_token_env"]:
            worker_settings["gateway_token_env"] = "PERF_BODY_STORE_GATEWAY_TOKEN"
            if (token := credential(token_name)) is not None:
                child_env["PERF_BODY_STORE_GATEWAY_TOKEN"] = token
        process = await asyncio.create_subprocess_exec(
            sys.executable, "-m", "perf_benchmark.plugins.saver.sqlite.body_store_server",
            stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, env=child_env,
        )
        assert process.stdin is not None and process.stdout is not None
        try:
            config = {"run_id": run_id, "directory": str(Path(directory) / run_id), "settings": worker_settings}
            process.stdin.write(json.dumps(config).encode() + b"\n")
            await process.stdin.drain()
            line = await asyncio.wait_for(process.stdout.readline(), timeout=30)
            if not line:
                raise RuntimeError("response body Saver exited during startup")
            info = json.loads(line)
            return cls(process, info["endpoint"], info["gateway_endpoint"], settings["gateway_grace_seconds"])
        except BaseException:
            process.stdin.close()
            if process.returncode is None:
                process.kill()
            await process.wait()
            raise

    async def _post(self, route, values):
        try:
            async with self.client.post(self.endpoint + "/" + route, json=values,
                                        allow_redirects=False) as response:
                if response.status != 200:
                    raise RuntimeError(f"response body Saver {route} returned HTTP {response.status}")
                return await response.json()
        except aiohttp.ClientError:
            raise RuntimeError(f"response body Saver unavailable during {route}") from None

    async def stop_intake(self):
        await self._post("stop_intake", {})

    async def pending(self):
        return await self._post("pending", {})

    async def verdicts(self, limit):
        return await self._post("verdicts", {"limit": limit})

    async def acknowledge(self, ids):
        await self._post("acknowledge", {"ids": list(ids)})

    async def diagnostics(self):
        return await self._post("diagnostics", {})

    async def close(self):
        await self.client.close()
        self.process.stdin.close()
        try:
            await asyncio.wait_for(self.process.wait(), 2)
        except TimeoutError:
            if self.process.returncode is None:
                self.process.kill()
            await self.process.wait()
        if self.process.returncode:
            raise RuntimeError(f"response body Saver exited with code {self.process.returncode}")
