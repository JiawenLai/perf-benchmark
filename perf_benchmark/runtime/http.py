from __future__ import annotations

from dataclasses import dataclass
from time import perf_counter_ns
from typing import AsyncIterator, Mapping

import aiohttp


@dataclass(frozen=True, slots=True)
class ReceivedChunk:
    data: bytes
    received_ns: int


class HttpResponse:
    def __init__(self, response: aiohttp.ClientResponse) -> None:
        self._response = response

    @property
    def status(self) -> int:
        return self._response.status

    async def text(self) -> str:
        data = await self._response.content.read(500)
        return data.decode(errors="replace")

    async def chunks(self) -> AsyncIterator[ReceivedChunk]:
        async for data in self._response.content.iter_any():
            yield ReceivedChunk(data, perf_counter_ns())


class _ResponseContext:
    def __init__(self, request) -> None:
        self.request = request

    async def __aenter__(self) -> HttpResponse:
        return HttpResponse(await self.request.__aenter__())

    async def __aexit__(self, exc_type, exc, traceback) -> None:
        await self.request.__aexit__(exc_type, exc, traceback)


class _StreamingJsonPayload(aiohttp.payload.Payload):
    def __init__(self, chunks: AsyncIterator[bytes], size: int) -> None:
        super().__init__(chunks, content_type="application/json")
        self._chunks = chunks
        self._size = size

    async def write(self, writer) -> None:
        async for chunk in self._chunks:
            await writer.write(chunk)

    def decode(
        self,
        encoding: str = "utf-8",
        errors: str = "strict",
    ) -> str:
        del encoding, errors
        raise TypeError("streaming request payload cannot be decoded eagerly")


class HttpTransport:
    def __init__(self, timeout_seconds: float) -> None:
        if timeout_seconds <= 0:
            raise ValueError("timeout_seconds must be positive")
        self._timeout = aiohttp.ClientTimeout(total=timeout_seconds)
        self._session: aiohttp.ClientSession | None = None

    async def prepare(self) -> None:
        if self._session is None:
            self._session = aiohttp.ClientSession(timeout=self._timeout)

    def post(
        self,
        url: str,
        *,
        body: AsyncIterator[bytes],
        content_length: int,
        headers: Mapping[str, str],
    ):
        if self._session is None:
            raise RuntimeError("HTTP transport is not prepared")
        return _ResponseContext(
            self._session.post(
                url,
                data=_StreamingJsonPayload(body, content_length),
                headers=dict(headers),
            )
        )

    async def close(self) -> None:
        if self._session is not None:
            await self._session.close()
            self._session = None


__all__ = ["HttpResponse", "HttpTransport", "ReceivedChunk"]
