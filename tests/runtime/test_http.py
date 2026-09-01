from time import perf_counter_ns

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
        def post(self, url, *, data, headers):
            observed["post_ns"] = perf_counter_ns()
            observed["url"] = url
            observed["size"] = data.size
            observed["headers"] = headers
            return Request()

    transport = HttpTransport(1)
    transport._session = Session()
    request = transport.post(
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
