from __future__ import annotations

from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import AsyncIterator

import aiohttp

from perf_benchmark.protocols.http import HttpRequest


@dataclass(slots=True)
class HttpResponseStream:
    status: int
    reason: str
    _response: aiohttp.ClientResponse

    async def iter_bytes(self) -> AsyncIterator[bytes]:
        async for data in self._response.content.iter_any():
            if data:
                yield data

    async def read(self, limit: int = 64 * 1024) -> bytes:
        data = await self._response.content.read(limit + 1)
        return data[:limit]


class AioHttpTransport:
    def __init__(self, *, timeout_s: float, max_connections: int = 0) -> None:
        if timeout_s <= 0:
            raise ValueError("timeout_s must be positive")
        self.timeout_s = timeout_s
        self.max_connections = max_connections
        self.session: aiohttp.ClientSession | None = None

    async def _ensure_session(self) -> aiohttp.ClientSession:
        if self.session is None or self.session.closed:
            connector = aiohttp.TCPConnector(
                limit=self.max_connections,
                ttl_dns_cache=300,
            )
            self.session = aiohttp.ClientSession(
                connector=connector,
                timeout=aiohttp.ClientTimeout(total=self.timeout_s),
                trust_env=True,
            )
        return self.session

    @asynccontextmanager
    async def send(self, request: HttpRequest):
        session = await self._ensure_session()
        async with session.post(
            request.url,
            headers=request.headers,
            json=request.json_body,
        ) as response:
            yield HttpResponseStream(response.status, response.reason or "", response)

    async def close(self) -> None:
        if self.session is not None and not self.session.closed:
            await self.session.close()
