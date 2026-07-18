from __future__ import annotations
from contextlib import ExitStack, asynccontextmanager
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
    def __init__(self, *, max_connections: int = 0) -> None:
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
                trust_env=True,
            )
        return self.session
    @asynccontextmanager
    async def send(self, request: HttpRequest):
        if request.timeout_s is None:
            raise ValueError("request timeout middleware was not applied")
        session = await self._ensure_session()
        with ExitStack() as files:
            kwargs = {"json": request.json_body}
            if request.multipart_body is not None:
                form = aiohttp.FormData()
                for name, value in request.multipart_body.fields.items():
                    form.add_field(name, value)
                for item in request.multipart_body.files:
                    form.add_field(
                        item.field_name,
                        files.enter_context(item.path.open("rb")),
                        filename=item.filename,
                        content_type=item.content_type,
                    )
                kwargs = {"data": form}
            async with session.post(
                request.url, headers=request.headers,
                timeout=aiohttp.ClientTimeout(total=request.timeout_s), **kwargs
            ) as response:
                yield HttpResponseStream(response.status, response.reason or "", response)
    async def close(self) -> None:
        if self.session is not None and not self.session.closed:
            await self.session.close()
