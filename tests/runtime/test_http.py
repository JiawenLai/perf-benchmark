from time import perf_counter_ns

import pytest

from perf_benchmark.runtime.http import HttpTransport, PreparedBody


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
    transport._session = Session()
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
    transport._session = Session()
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
