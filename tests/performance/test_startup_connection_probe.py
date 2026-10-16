import asyncio
import errno
import socket
from types import SimpleNamespace

from aiohttp import ClientSession, ClientTimeout, TCPConnector, web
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
                        lambda *, kind: [SimpleNamespace(status="TIME_WAIT", family=socket.AF_INET,
                                                         laddr=SimpleNamespace(port=49152)),
                                         SimpleNamespace(status="ESTABLISHED", family=socket.AF_INET,
                                                         laddr=SimpleNamespace(port=49153))])

    def unexpected(*args, **kwargs):
        raise AssertionError("Linux must not use Darwin netstat options")

    monkeypatch.setattr("benchmarks.startup_connection_probe.subprocess.run", unexpected)
    monkeypatch.setattr("benchmarks.startup_connection_probe.Path", lambda path:
                        SimpleNamespace(read_text=lambda: "49152 65535\n"))
    snapshot = error_snapshot()
    assert snapshot["system_tcp_states"] == {"TIME_WAIT": 1, "ESTABLISHED": 1}
    assert "socket_counts_error" not in snapshot
    assert snapshot["system_tcp_ipv4_ephemeral_ports"]["distinct_local_ports"] == 2


def test_darwin_port_snapshot_counts_distinct_ipv4_ports_not_connections(monkeypatch):
    monkeypatch.setattr("benchmarks.startup_connection_probe.sys.platform", "darwin")
    calls = []

    def collect(command, **kwargs):
        calls.append(command)
        if command[0] == "sysctl":
            return SimpleNamespace(stdout="49152\n65535\n")
        return SimpleNamespace(stdout="""Active Internet connections (including servers)
Proto Recv-Q Send-Q Local Address Foreign Address (state)
tcp4 0 0 127.0.0.1.49152 127.0.0.1.12345 TIME_WAIT
tcp4 0 0 192.0.2.1.49152 192.0.2.2.12345 ESTABLISHED
tcp4 0 0 127.0.0.1.65535 127.0.0.1.12345 SYN_SENT
tcp4 0 0 *.12345 *.* LISTEN
tcp6 0 0 ::1.49153 ::1.12345 ESTABLISHED
""")

    monkeypatch.setattr("benchmarks.startup_connection_probe.subprocess.run", collect)
    snapshot = error_snapshot()
    ports = snapshot["system_tcp_ipv4_ephemeral_ports"]
    assert ports["range"] == [49152, 65535]
    assert ports["range_size"] == 16384
    assert ports["tcp_entries_in_range"] == 3
    assert ports["distinct_local_ports"] == 2
    assert ports["distinct_local_port_fraction"] == 2 / 16384
    assert ports["states"] == {"TIME_WAIT": 1, "ESTABLISHED": 1, "SYN_SENT": 1}
    assert ports["sample_finished_ns"] >= ports["sample_started_ns"]
    assert snapshot["system_tcp_states"]["ESTABLISHED"] == 2
    assert len(calls) == 2


def test_port_range_survives_tcp_table_collection_failure(monkeypatch):
    monkeypatch.setattr("benchmarks.startup_connection_probe.sys.platform", "darwin")

    def collect(command, **kwargs):
        if command[0] == "sysctl":
            return SimpleNamespace(stdout="49152\n65535\n")
        raise PermissionError("TCP table unavailable")

    monkeypatch.setattr("benchmarks.startup_connection_probe.subprocess.run", collect)
    snapshot = error_snapshot()
    assert snapshot["ephemeral_port_range"] == [49152, 65535]
    assert snapshot["socket_counts_error"] == "PermissionError"
    assert "system_tcp_ipv4_ephemeral_ports" not in snapshot


@pytest.mark.parametrize("range_output", ["", "49152\n", "65535\n49152\n", "0\n65535\n"])
def test_port_range_unavailable_never_reports_zero_usage(monkeypatch, range_output):
    monkeypatch.setattr("benchmarks.startup_connection_probe.sys.platform", "darwin")

    def collect(command, **kwargs):
        return SimpleNamespace(stdout=range_output if command[0] == "sysctl" else
                               "tcp4 0 0 127.0.0.1.49152 127.0.0.1.12345 TIME_WAIT\n")

    monkeypatch.setattr("benchmarks.startup_connection_probe.subprocess.run", collect)
    snapshot = error_snapshot()
    assert snapshot["system_tcp_states"] == {"TIME_WAIT": 1}
    assert snapshot["ephemeral_port_usage_error"] == "ValueError"
    assert "system_tcp_ipv4_ephemeral_ports" not in snapshot


@pytest.mark.parametrize("row", ["tcp4 0 0 unrecognized-endpoint *.* TIME_WAIT",
                                  "tcp4 0 0 127.0.0.1.70000 *.* TIME_WAIT",
                                  "tcp4 incomplete"])
def test_malformed_local_port_is_unavailable_not_zero(monkeypatch, row):
    monkeypatch.setattr("benchmarks.startup_connection_probe.sys.platform", "darwin")

    def collect(command, **kwargs):
        return SimpleNamespace(stdout="49152\n65535\n" if command[0] == "sysctl" else
                               row + "\n")

    monkeypatch.setattr("benchmarks.startup_connection_probe.subprocess.run", collect)
    snapshot = error_snapshot()
    assert snapshot["socket_counts_error"] == "ValueError"
    assert "system_tcp_ipv4_ephemeral_ports" not in snapshot


async def test_real_http_timeout_keeps_existing_startup_evidence(monkeypatch):
    release = asyncio.Event()
    calls = []
    snapshot = {"process_fd_count": 3}

    async def start(request):
        calls.append(request.path)
        await release.wait()
        return web.json_response({"start": 1, "end": 2})

    app = web.Application()
    app.router.add_post("/control/start", start)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    monkeypatch.setattr("benchmarks.startup_connection_probe.error_snapshot", lambda sockets: snapshot)
    sockets = []
    try:
        async with ClientSession(connector=TCPConnector(socket_factory=make_socket_factory(sockets)),
                                 timeout=ClientTimeout(total=.02)) as client:
            with pytest.raises(TimeoutError) as raised:
                await request_start_window(client, f"http://127.0.0.1:{runner.addresses[0][1]}",
                                           warmup=1, duration=60, sockets=sockets)
        evidence = raised.value.benchmark_startup_connection
        assert evidence["original_errno"] is None
        assert evidence["snapshot"] is snapshot
        assert evidence["sockets"][0]["initial_local"] == ("0.0.0.0", 0)
        assert calls == ["/control/start"]
    finally:
        release.set()
        await runner.cleanup()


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

    def snapshot(observed_sockets):
        assert observed_sockets == sockets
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


def test_darwin_failure_snapshot_limits_peer_counts_and_keeps_time_wait(monkeypatch):
    monkeypatch.setattr("benchmarks.startup_connection_probe.sys.platform", "darwin")
    monkeypatch.setattr("benchmarks.startup_connection_probe.psutil.net_if_addrs", lambda: {
        "lo0": [SimpleNamespace(family=socket.AF_INET, address="127.0.0.1")],
        "en0": [SimpleNamespace(family=socket.AF_INET, address="192.0.2.1")]})
    monkeypatch.setattr("benchmarks.startup_connection_probe.psutil.net_if_stats", lambda: {
        "lo0": SimpleNamespace(isup=True)})

    def collect(command, **kwargs):
        if command[:2] == ["sysctl", "-n"]:
            return SimpleNamespace(stdout="49152\n65535\n")
        if command[0] == "sysctl":
            return SimpleNamespace(stdout="net.inet.ip.portrange.first: 49152\nnet.inet.tcp.randomize_ports: 0\n")
        if command[0] == "route":
            assert command == ["route", "-n", "get", "-inet", "127.0.0.1"]
            return SimpleNamespace(stdout="destination: 127.0.0.1\ninterface: lo0\nflags: <UP,HOST,LOCAL>\n")
        return SimpleNamespace(stdout="""tcp4 0 0 127.0.0.1.49152 127.0.0.1.12345 TIME_WAIT
tcp4 0 0 127.0.0.1.49153 127.0.0.1.12345 SYN_SENT
tcp4 0 0 127.0.0.1.49154 127.0.0.1.54321 ESTABLISHED
tcp4 0 0 192.0.2.1.49152 127.0.0.1.12345 ESTABLISHED
tcp4 0 0 *.49155 *.* LISTEN
tcp6 0 0 ::1.49152 ::1.12345 TIME_WAIT
""")

    monkeypatch.setattr("benchmarks.startup_connection_probe.subprocess.run", collect)
    snapshot = error_snapshot([{"family": socket.AF_INET,
        "requested_peer": ("127.0.0.1", 12345), "initial_local": ("0.0.0.0", 0)}])
    peer, = snapshot["requested_peer_visibility"]
    assert peer["same_destination"]["tcp_entries"] == 3
    assert peer["same_destination"]["distinct_local_ports"] == 2
    assert peer["same_destination"]["states"] == {"TIME_WAIT": 1, "SYN_SENT": 1, "ESTABLISHED": 1}
    loopback = next(row for row in peer["source_visibility"] if row["address"] == "127.0.0.1")
    assert loopback["same_destination"]["distinct_local_ports_in_range"] == 2
    assert loopback["local_and_wildcard"]["distinct_local_ports_in_range"] == 4
    assert peer["route_interface"] == {"name": "lo0", "ipv4_addresses": ["127.0.0.1"], "is_up": True}
    assert peer["sample_finished_ns"] >= peer["sample_started_ns"] >= snapshot["at_ns"]
    assert snapshot["finished_ns"] >= peer["sample_finished_ns"]
    assert snapshot["allocator_settings"]["net.inet.tcp.randomize_ports"] == "0"
    assert "54321" not in str(snapshot)


def test_peer_route_failure_preserves_tcp_visibility(monkeypatch):
    monkeypatch.setattr("benchmarks.startup_connection_probe.sys.platform", "darwin")

    def collect(command, **kwargs):
        if command[0] == "route":
            raise OSError("route unavailable")
        if command[:2] == ["sysctl", "-n"]:
            return SimpleNamespace(stdout="49152\n65535\n")
        if command[0] == "sysctl":
            raise OSError("allocator unavailable")
        return SimpleNamespace(stdout="tcp4 0 0 127.0.0.1.49152 127.0.0.1.12345 TIME_WAIT\n")

    monkeypatch.setattr("benchmarks.startup_connection_probe.subprocess.run", collect)
    snapshot = error_snapshot([{"family": socket.AF_INET, "requested_peer": ("127.0.0.1", 12345)}])
    peer, = snapshot["requested_peer_visibility"]
    assert peer["same_destination"]["states"] == {"TIME_WAIT": 1}
    assert peer["route_inspection_error"] == "OSError"
    assert "route_interface" not in peer
    assert snapshot["allocator_settings_error"] == "OSError"
    assert "allocator_settings" not in snapshot


def test_peer_route_survives_missing_tcp_table_without_zero_counts(monkeypatch):
    monkeypatch.setattr("benchmarks.startup_connection_probe.sys.platform", "darwin")
    monkeypatch.setattr("benchmarks.startup_connection_probe.psutil.net_if_addrs", lambda: {
        "lo0": [SimpleNamespace(family=socket.AF_INET, address="127.0.0.1")]})
    monkeypatch.setattr("benchmarks.startup_connection_probe.psutil.net_if_stats", lambda: {
        "lo0": SimpleNamespace(isup=True)})

    def collect(command, **kwargs):
        if command[:2] == ["sysctl", "-n"]:
            return SimpleNamespace(stdout="49152\n65535\n")
        if command[0] == "sysctl":
            return SimpleNamespace(stdout="net.inet.tcp.randomize_ports: 0\n")
        if command[0] == "route":
            return SimpleNamespace(stdout="interface: lo0\n")
        raise PermissionError("TCP table unavailable")

    monkeypatch.setattr("benchmarks.startup_connection_probe.subprocess.run", collect)
    snapshot = error_snapshot([{"family": socket.AF_INET, "requested_peer": ("127.0.0.1", 12345)}])
    peer, = snapshot["requested_peer_visibility"]
    assert snapshot["socket_counts_error"] == "PermissionError"
    assert peer["route_interface"]["is_up"] is True
    assert peer["tcp_visibility_unavailable"] == "TCP table collection failed"
    assert "same_destination" not in peer
    assert "source_visibility" not in peer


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
                        lambda sockets: {"process_fd_count": 3, "ipv4_source_addresses": ["127.0.0.1"]})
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
    evidence = row["startup_connection"]
    assert evidence["snapshot_finished_after_error_ns"] >= evidence["snapshot_started_after_error_ns"] >= 0
    peer, = evidence["snapshot"]["requested_peer_visibility"]
    assert peer["requested_peer"] == ["127.0.0.1", port]
    assert "states" in peer["same_destination"]


@pytest.mark.parametrize("attempts", [0, 513])
async def test_probe_bounds_connection_churn(attempts):
    with pytest.raises(ValueError, match="between 1 and 512"):
        await probe_startup("http://127.0.0.1:1", attempts)
