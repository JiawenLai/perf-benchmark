import errno
import socket
from types import SimpleNamespace

from aiohttp import web
import pytest

from benchmarks.startup_connection_probe import (
    RecordedSocket, error_snapshot, make_socket_factory, probe_startup, request_start_window,
)


def test_socket_close_inspection_is_best_effort(monkeypatch):
    evidence = {}
    sock = RecordedSocket(socket.AF_INET, socket.SOCK_STREAM, 0, evidence)

    def unavailable():
        raise OSError(errno.EBADF, "inspection failed")

    monkeypatch.setattr(sock, "getsockname", unavailable)
    try:
        sock.close()
        assert sock.fileno() == -1
        assert evidence["local_before_close_error"] == "OSError"
    finally:
        socket.socket.close(sock)


def test_linux_socket_snapshot_uses_psutil_without_netstat(monkeypatch):
    monkeypatch.setattr("benchmarks.startup_connection_probe.sys.platform", "linux")
    monkeypatch.setattr("benchmarks.startup_connection_probe.psutil.net_connections",
                        lambda *, kind: [SimpleNamespace(status="TIME_WAIT"),
                                         SimpleNamespace(status="ESTABLISHED")])

    def unexpected(*args, **kwargs):
        raise AssertionError("Linux must not use Darwin netstat options")

    monkeypatch.setattr("benchmarks.startup_connection_probe.subprocess.run", unexpected)
    snapshot = error_snapshot()
    assert snapshot["system_tcp_states"] == {"TIME_WAIT": 1, "ESTABLISHED": 1}
    assert "socket_counts_error" not in snapshot


def test_socket_snapshot_failure_is_unavailable_not_zero(monkeypatch):
    monkeypatch.setattr("benchmarks.startup_connection_probe.sys.platform", "linux")

    def denied(*, kind):
        raise PermissionError("socket table unavailable")

    monkeypatch.setattr("benchmarks.startup_connection_probe.psutil.net_connections", denied)
    snapshot = error_snapshot()
    assert snapshot["socket_counts_error"] == "PermissionError"
    assert "system_tcp_states" not in snapshot


def test_socket_factory_observes_unbound_default_socket():
    evidence = []
    factory = make_socket_factory(evidence)
    with factory((socket.AF_INET, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", ("127.0.0.1", 1234))) as sock:
        assert sock.getsockname() == ("0.0.0.0", 0)
        assert sock.getsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR) == 0
    assert evidence[0]["requested_peer"] == ("127.0.0.1", 1234)


async def test_successful_start_returns_original_window():
    window = {"start": 1, "end": 2}

    class Response:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            pass

        def raise_for_status(self):
            pass

        async def json(self):
            return window

    calls = []

    class Client:
        def post(self, url, *, json):
            calls.append((url, json))
            return Response()

    result = await request_start_window(Client(), "http://127.0.0.1:1234",
                                        warmup=1, duration=60, sockets=[])
    assert result is window
    assert calls == [("http://127.0.0.1:1234/control/start", {"warmup": 1, "duration": 60})]


@pytest.mark.parametrize("snapshot_fails", [False, True])
async def test_start_preserves_original_errno_and_exception_identity(monkeypatch, snapshot_fails):
    failure = OSError(errno.EADDRNOTAVAIL, "Can't assign requested address")
    calls = []
    sockets = [{"initial_local": ("0.0.0.0", 0)}]

    class Client:
        def post(self, url, *, json):
            calls.append(url)
            raise failure

    def snapshot():
        if snapshot_fails:
            raise RuntimeError("diagnostic failed")
        return {"ipv4_source_addresses": ["127.0.0.1"]}

    monkeypatch.setattr("benchmarks.startup_connection_probe.error_snapshot", snapshot)
    with pytest.raises(OSError) as raised:
        await request_start_window(Client(), "http://127.0.0.1:56567",
                                   warmup=1, duration=60, sockets=sockets)
    assert raised.value is failure
    assert len(calls) == 1
    evidence = failure.benchmark_startup_connection
    assert evidence["operation"] == "POST /control/start"
    assert evidence["original_errno"] == errno.EADDRNOTAVAIL
    assert evidence["sockets"] == sockets
    assert evidence["snapshot"] == ({"collection_error": "RuntimeError"} if snapshot_fails
                                    else {"ipv4_source_addresses": ["127.0.0.1"]})


async def test_probe_retains_fresh_control_socket_identities():
    windows = []

    async def start(request):
        assert await request.json() == {"warmup": .01, "duration": .01}
        windows.append(request.transport.get_extra_info("peername"))
        return web.json_response({"start": 1, "end": 2})

    app = web.Application()
    app.router.add_post("/control/start", start)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    try:
        port = runner.addresses[0][1]
        report = await probe_startup(f"http://127.0.0.1:{port}", 3)
    finally:
        await runner.cleanup()
    assert report["success"]
    assert len(report["attempts"]) == len(windows) == 3
    assert len(set(windows)) == 3
    assert [row["sockets"][0]["connected_local"] for row in report["attempts"]] == windows
    assert [row["sockets"][0]["local_before_close"] for row in report["attempts"]] == windows
    assert all(row["window"] == {"start": 1, "end": 2} for row in report["attempts"])


async def test_probe_preserves_errno_and_does_not_retry_failure(monkeypatch):
    posts = []

    class FailedClient:
        def __init__(self, *, connector, timeout):
            self.connector = connector

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            await self.connector.close()

        def post(self, url, **kwargs):
            posts.append(url)
            raise OSError(errno.EADDRNOTAVAIL, "Can't assign requested address")

    monkeypatch.setattr("benchmarks.startup_connection_probe.aiohttp.ClientSession", FailedClient)
    monkeypatch.setattr("benchmarks.startup_connection_probe.error_snapshot",
                        lambda: {"process_fd_count": 3, "ipv4_source_addresses": ["127.0.0.1"]})
    report = await probe_startup("http://127.0.0.1:56567", 3)
    assert not report["success"]
    assert len(report["attempts"]) == len(posts) == 1
    assert report["attempts"][0]["error"]["errno"] == errno.EADDRNOTAVAIL
    assert report["attempts"][0]["error"]["errno_name"] == "EADDRNOTAVAIL"
    assert report["attempts"][0]["startup_connection"]["snapshot"]["ipv4_source_addresses"] == ["127.0.0.1"]


async def test_closed_listener_is_retained_as_refused_without_retry():
    app = web.Application()
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    port = runner.addresses[0][1]
    await runner.cleanup()
    report = await probe_startup(f"http://127.0.0.1:{port}", 3)
    assert not report["success"]
    assert len(report["attempts"]) == 1
    row = report["attempts"][0]
    assert row["error"]["errno"] == errno.ECONNREFUSED
    assert row["sockets"][0]["initial_local"] == ("0.0.0.0", 0)
    assert "local_before_close" in row["sockets"][0]
    assert "127.0.0.1" in row["startup_connection"]["snapshot"]["ipv4_source_addresses"]
    assert row["startup_connection"]["snapshot"]["process_fd_count"] > 0


@pytest.mark.parametrize("attempts", [0, 513])
async def test_probe_bounds_connection_churn(attempts):
    with pytest.raises(ValueError, match="between 1 and 512"):
        await probe_startup("http://127.0.0.1:1", attempts)
