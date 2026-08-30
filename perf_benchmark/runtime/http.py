from __future__ import annotations

from typing import Any, Mapping

import aiohttp


class HttpTransport:
    def __init__(self, timeout_seconds: float) -> None:
        if timeout_seconds <= 0:
            raise ValueError("timeout_seconds must be positive")
        self._timeout = aiohttp.ClientTimeout(total=timeout_seconds)
        self._session: aiohttp.ClientSession | None = None

    async def prepare(self) -> None:
        if self._session is None:
            self._session = aiohttp.ClientSession(timeout=self._timeout)

    def post(self, url: str, *, body: Mapping[str, Any], headers: Mapping[str, str]):
        if self._session is None:
            raise RuntimeError("HTTP transport is not prepared")
        return self._session.post(url, json=dict(body), headers=dict(headers))

    async def close(self) -> None:
        if self._session is not None:
            await self._session.close()
            self._session = None


__all__ = ["HttpTransport"]
