from time import perf_counter_ns

import pytest
import aiohttp
from unittest.mock import Mock

from perf_benchmark.runtime.http import HttpResponse, HttpTransport, PreparedBody


async def test_response_timestamps_each_raw_chunk_before_consumer_work(monkeypatch) -> None:
    class Content:
        async def iter_any(self):
            yield b"first"
            yield b"second"

    class Response:
        status = 200
        content = Content()

    ticks = iter((11, 22))
    monkeypatch.setattr("perf_benchmark.runtime.http.perf_counter_ns", lambda: next(ticks))
    response = HttpResponse(None, "", None, {}, "POST")
    response._response = Mock(spec=aiohttp.ClientResponse, status=200, content=Content())
    chunks = response.chunks()

    first = await anext(chunks)
    assert (first.data, first.received_ns) == (b"first", 11)
    second = await anext(chunks)
    assert (second.data, second.received_ns) == (b"second", 22)


async def test_http_transport_starts_timing_immediately_before_post() -> None:
    observed = {}

    class Content:
        async def iter_any(self):
            if False:
                yield b""

    class Response:
        status = 200
        content = Content()

    class Request:
        async def __aenter__(self):
            return Response()

        async def __aexit__(self, exc_type, exc, traceback):
            pass

    class Session:
        def request(self, method, url, *, data, headers):
            observed["post_ns"] = perf_counter_ns()
            observed["url"] = url
            observed["size"] = data.size
            observed["headers"] = headers
            return Request()

    transport = HttpTransport(1)
    transport._session = Mock(spec=aiohttp.ClientSession, request=Session().request)
    request = transport.request(
        "http://example.test",
        body=PreparedBody((b"{", b"}"), 2),
        headers={"x-test": "yes"},
    )
    async with request as response:
        assert response.request_started_ns <= observed["post_ns"]
    assert observed == {
        "post_ns": observed["post_ns"],
        "url": "http://example.test",
        "size": 2,
        "headers": {"x-test": "yes"},
    }


async def test_http_payload_releases_mmap_view_after_socket_write() -> None:
    written = []

    class Writer:
        async def write(self, segment):
            written.append(bytes(segment))

    class Content:
        async def iter_any(self):
            if False:
                yield b""

    class Response:
        status = 200
        content = Content()

    class Request:
        def __init__(self, payload):
            self.payload = payload

        async def __aenter__(self):
            await self.payload.write(Writer())
            return Response()

        async def __aexit__(self, exc_type, exc, traceback):
            pass

    class Session:
        def request(self, method, url, *, data, headers):
            del url, headers
            return Request(data)

    view = memoryview(bytearray(b"body"))
    transport = HttpTransport(1)
    transport._session = Mock(spec=aiohttp.ClientSession, request=Session().request)
    request = transport.request(
        "http://example.test",
        body=PreparedBody((view,), 4),
        headers={},
    )
    async with request:
        pass

    assert written == [b"body"]
    with pytest.raises(ValueError, match="released memoryview"):
        len(view)


@pytest.mark.parametrize("fail", [False, True])
async def test_prepared_body_release_does_not_depend_on_traceback_collection(fail):
    from perf_benchmark.pipeline.payloads import BlobStore
    from perf_benchmark.runtime.http import _PreparedJsonPayload

    store = BlobStore()
    ref = store.append(b"request")
    store.seal()
    body = PreparedBody((store.view(ref),), 7)
    retained = []

    class Writer:
        async def write(self, segment):
            assert bytes(segment) == b"request"
            if fail:
                raise ConnectionError("socket write failed")

    payload = _PreparedJsonPayload(body)
    try:
        await payload.write(Writer())
    except ConnectionError as exc:
        retained.append(exc)
    body.release()
    body.release()
    store.close()
    assert len(retained) == int(fail)
    with pytest.raises(ValueError, match="released memoryview"):
        bytes(body.segments[0])
