from __future__ import annotations

from dataclasses import dataclass
from time import perf_counter_ns
from typing import AsyncIterator, Mapping

import aiohttp


@dataclass(slots=True)
class RequestTiming:
    started_ns: int | None = None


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
    def __init__(
        self,
        response: aiohttp.ClientResponse,
        timing: RequestTiming,
    ) -> None:
        self._response = response
        self._timing = timing

    @property
    def status(self) -> int:
        return self._response.status

    @property
    def request_started_ns(self) -> int:
        if self._timing.started_ns is None:
            raise RuntimeError("request body was not started")
        return self._timing.started_ns

    async def chunks(self) -> AsyncIterator[ReceivedChunk]:
        async for data in self._response.content.iter_any():
            yield ReceivedChunk(data, perf_counter_ns())

    def close(self) -> None:
        self._response.close()


class _ResponseContext:
    def __init__(self, session, url, body, headers, timing: RequestTiming, method) -> None:
        self._session = session
        self._url = url
        self._body = body
        self._headers = headers
        self.timing = timing
        self.method = method
        self.request = None

    @property
    def request_started_ns(self) -> int | None:
        return self.timing.started_ns

    async def __aenter__(self) -> HttpResponse:
        self.timing.started_ns = perf_counter_ns()
        self.request = self._session.request(
            self.method,
            self._url,
            data=_PreparedJsonPayload(self._body)
            if isinstance(self._body, PreparedBody)
            else self._body,
            headers=self._headers,
        )
        return HttpResponse(await self.request.__aenter__(), self.timing)

    async def __aexit__(self, exc_type, exc, traceback) -> None:
        if self.request is not None:
            await self.request.__aexit__(exc_type, exc, traceback)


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
        timing = RequestTiming()
        return _ResponseContext(
            self._session,
            url,
            body,
            dict(headers),
            timing,
            method,
        )

    async def close(self) -> None:
        if self._session is not None:
            await self._session.close()
            self._session = None

    def websocket(self, url, headers):
        if self._session is None:
            raise RuntimeError("HTTP transport is not prepared")
        return self._session.ws_connect(url, headers=headers)


__all__ = ["HttpResponse", "HttpTransport", "PreparedBody", "ReceivedChunk"]
