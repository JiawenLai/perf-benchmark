from __future__ import annotations

from dataclasses import dataclass
from time import perf_counter_ns
from typing import AsyncIterator, Mapping

import aiohttp


@dataclass(frozen=True, slots=True)
class PreparedBody:
    segments: tuple[bytes | memoryview, ...]
    content_length: int
    content_type: str = "application/json"

    def release(self) -> None:
        for segment in self.segments:
            if isinstance(segment, memoryview):
                segment.release()


@dataclass(frozen=True, slots=True)
class ReceivedChunk:
    data: bytes
    received_ns: int


class HttpResponse:
    """One owner for the request context, raw response and send timestamp."""

    _response: aiohttp.ClientResponse

    def __init__(self, session, url, body, headers, method) -> None:
        self._session, self._url = session, url
        self._body, self._headers, self._method = body, headers, method
        self.request_started_ns: int | None = None
        self._request = None

    async def __aenter__(self) -> HttpResponse:
        self.request_started_ns = perf_counter_ns()
        self._request = self._session.request(
            self._method,
            self._url,
            data=_PreparedJsonPayload(self._body)
            if isinstance(self._body, PreparedBody)
            else self._body,
            headers=self._headers,
        )
        self._response = await self._request.__aenter__()
        return self

    async def __aexit__(self, exc_type, exc, traceback) -> None:
        if self._request is not None:
            await self._request.__aexit__(exc_type, exc, traceback)

    @property
    def status(self) -> int:
        return self._response.status

    async def chunks(self) -> AsyncIterator[ReceivedChunk]:
        async for data in self._response.content.iter_any():
            yield ReceivedChunk(data, perf_counter_ns())

    def close(self) -> None:
        self._response.close()


class _PreparedJsonPayload(aiohttp.payload.Payload):
    def __init__(self, body: PreparedBody) -> None:
        super().__init__(body, content_type=body.content_type)
        self._segments = body.segments
        self._size = body.content_length

    async def write(self, writer) -> None:
        try:
            for segment in self._segments:
                await writer.write(segment)
        finally:
            self._value.release()
            self._segments = ()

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
            self._session = aiohttp.ClientSession(
                timeout=self._timeout,
                connector=aiohttp.TCPConnector(limit=0),
            )

    def request(
        self,
        url: str,
        *,
        body: PreparedBody,
        headers: Mapping[str, str],
        method: str = "POST",
    ):
        if self._session is None:
            raise RuntimeError("HTTP transport is not prepared")
        return HttpResponse(self._session, url, body, dict(headers), method)

    async def close(self) -> None:
        if self._session is not None:
            await self._session.close()
            self._session = None

    def websocket(self, url, headers):
        if self._session is None:
            raise RuntimeError("HTTP transport is not prepared")
        return self._session.ws_connect(url, headers=headers)
