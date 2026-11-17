"""Client overhead calibration against a fixed TTFT/ITL mock."""
import asyncio
import errno
import json
import socket
import subprocess
import sys
from itertools import count
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from benchmarks import client_overhead
from benchmarks.client_overhead import annotate, calibrate, main, strip_overhead
from benchmarks.startup_connection_probe import _tcp_snapshot


def _require_mock_listen_capacity(concurrency):
    if sys.platform != "darwin" or concurrency != 1000:
        return
    limit = int(subprocess.check_output(
        ["/usr/sbin/sysctl", "-n", "kern.ipc.somaxconn"], text=True,
    ))
    if limit < concurrency:
        pytest.skip(f"macOS kern.ipc.somaxconn={limit} is below the C{concurrency} mock connection burst")


@pytest.mark.parametrize("option_errno,pending_errno,reset", [
    (errno.EINVAL, errno.ECONNRESET, True),
    (errno.ECONNRESET, 0, True),
    (errno.EINVAL, 0, False),
    (errno.EPERM, 0, False),
    (errno.EINVAL, errno.EPERM, False),
    (errno.EINVAL, OSError(errno.EBADF, "inspection failed"), False),
])
def test_mock_discards_reset_peer_before_accepting_next_connection(option_errno, pending_errno, reset):
    broken, healthy = Mock(), Mock()
    failure = OSError(option_errno, "socket option failed")
    broken.setsockopt.side_effect = failure
    if isinstance(pending_errno, OSError):
        broken.getsockopt.side_effect = pending_errno
    else:
        broken.getsockopt.return_value = pending_errno
    server = client_overhead._Mock.__new__(client_overhead._Mock)
    server._listen = Mock()
    server._listen.accept.side_effect = [(broken, ()), (healthy, ()), BlockingIOError()]
    server._sel, server._ident, server._conns = Mock(), 0, {}
    server.ledger = client_overhead._Ledger()
    if reset:
        server._accept()
        assert server.ledger.connections_accepted() == 2
        connection, = server._conns.values()
        assert connection.sock is healthy
        server._sel.register.assert_called_once()
        healthy.close.assert_not_called()
    else:
        with pytest.raises(OSError) as caught:
            server._accept()
        assert caught.value is failure
        assert not server._conns and server.ledger.connections_accepted() == 1
        server._sel.register.assert_not_called()
    broken.close.assert_called_once()


def test_client_intervals_read_received_ns_not_the_following_field():
    started = 1_000_000_000
    # Index 1 is a 100 ms decoy. Using it as the clock would report TTFT 150 ms.
    samples = tuple(
        (started + int((50 + index * 10) * 1e6), started + int((150 + index * 10) * 1e6), 1)
        for index in range(4)
    )
    parsed = client_overhead._client_intervals(SimpleNamespace(
        status="succeeded",
        started_ns=started,
        usage={"completion_tokens": 4},
        samples=samples,
    ))
    assert parsed == (50.0, [10.0, 10.0, 10.0])


def test_client_intervals_reject_a_row_that_is_not_the_received_ns_triple():
    started = 1_000_000_000
    base = dict(status="succeeded", started_ns=started, usage={"completion_tokens": 4})
    short = client_overhead._client_intervals(SimpleNamespace(
        **base, samples=[(started, 1)] * 4,
    ))
    assert short == "content sample must be a received_ns, delta_chars, output_components triple"
    wrong_clock = client_overhead._client_intervals(SimpleNamespace(
        **base, samples=[("not-a-timestamp", 1, 1)] * 4,
    ))
    assert wrong_clock == "content sample index 0 is not an integer received_ns"


def test_strip_overhead_annotates_without_replacing_the_measured_value():
    annotated = strip_overhead(78.0, 28.0)
    assert annotated["measured_ms"] == 78.0
    assert annotated["stripped_ms"] == 50.0
    assert annotated["availability"] == "estimated"
    assert annotated["formal_metric"] == "unchanged"


def test_strip_overhead_rejects_non_finite_values():
    with pytest.raises(ValueError, match="finite"):
        strip_overhead(float("nan"), 1.0)


def test_annotate_shifts_summary_by_p50_schedule_error():
    annotated = annotate(
        {"mean_ms": 51.2, "p50_ms": 50.4, "p99_ms": 52.0, "n": 3, "min_ms": 50.1, "max_ms": 52.0},
        50.0,
    )
    assert annotated["client_overhead_ms"] == pytest.approx(0.4)
    assert annotated["stripped_ms"]["p50_ms"] == pytest.approx(50.0)
    assert annotated["stripped_ms"]["mean_ms"] == pytest.approx(50.8)
    assert annotated["formal_metric"] == "unchanged"


def test_annotate_cli_strips_a_measured_report(tmp_path, capsys):
    measured = tmp_path / "measured.json"
    calibration = tmp_path / "calibration.json"
    measured.write_text(json.dumps({"ttft_ms": 78.0, "itl_ms": 12.0}))
    calibration.write_text(json.dumps({
        "ttft_overhead_ms": 28.0,
        "itl_overhead_ms": 1.5,
    }))
    assert main(["--annotate", str(measured), "--calibration", str(calibration)]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["formal_metric"] == "unchanged"
    assert payload["ttft"]["stripped_ms"] == pytest.approx(50.0)
    assert payload["itl"]["stripped_ms"] == pytest.approx(10.5)
    assert payload["ttft"]["measured_ms"] == 78.0


@pytest.mark.parametrize("concurrency,requests", [(1, 8), (1000, 1000)])
async def test_calibration_records_complete_measurements(concurrency, requests):
    _require_mock_listen_capacity(concurrency)
    report = await calibrate([concurrency], requests=requests)
    level = report["levels"][0]
    details = json.dumps(report, indent=2)
    assert level["warmup_failed"] == 0, details
    assert level["failed"] == 0, details
    assert level["measured_requests"] == requests, details
    assert level["server"]["requests"] == requests, details
    for metric, expected in (("ttft", requests), ("itl", requests * 3)):
        for source in ("client_ms", "server_emit_ms", "client_overhead_vs_server_emit_ms"):
            assert level[source][metric]["n"] == expected, details
        assert level["client_ms"][metric]["min_ms"] >= 0, details
    assert level["annotation"]["ttft"]["stripped_ms"]["p50_ms"] == pytest.approx(50.0)
    assert level["annotation"]["ttft"]["formal_metric"] == "unchanged"
    assert report["kind"] == "client-overhead-calibration-v2"
    assert report["formal_metrics"] == "unchanged"
    assert report["reference"]["mean_ttft_error_ms"] == {"python": 294.42, "rust": 28.08}
    assert "p50 acceptance threshold" in report["improvement_path"]
    assert "does not claim that host root cause is fixed" in report["improvement_path"]
    phases = level["ttft_phase_ms"]
    assert phases["request_start_to_mock_origin"]["n"] == requests
    assert phases["first_emit_marker_to_client_read"]["n"] == requests
    paired = level["client_overhead_vs_server_emit_ms"]["ttft"]["mean_ms"]
    assert sum(phase["mean_ms"] for phase in phases.values()) == pytest.approx(paired)


async def test_malformed_content_sample_counts_as_request_failure(monkeypatch):
    ledger = client_overhead._Ledger()
    started_ns = 1_000_000_000

    async def wave(trial, url, count, concurrency, ids):
        results = []
        for index in range(count):
            request_id = next(ids)
            ledger.add(request_id, started_ns, [50.0, 60.0, 70.0, 80.0])
            if index == 0:
                samples = [(started_ns + 50_000_000, 1)] * 4
            else:
                samples = [
                    (started_ns + int((50 + offset * 10) * 1e6), 1, 1) for offset in range(4)
                ]
            results.append((request_id, SimpleNamespace(
                status="succeeded",
                started_ns=started_ns,
                usage={"completion_tokens": 4},
                samples=samples,
            )))
        return results

    monkeypatch.setattr(client_overhead, "_wave", wave)
    level = await client_overhead.measure_level(None, "unused", ledger, 1, 2, map(str, count()))
    assert level["failed"] == 1
    assert level["failure_samples"] == [
        "1: content sample must be a received_ns, delta_chars, output_components triple",
    ]
    assert level["client_ms"]["ttft"]["p50_ms"] == pytest.approx(50.0)
    assert level["client_ms"]["itl"]["p50_ms"] == pytest.approx(10.0)
    assert not level["performance_gate"]["passed"]
    assert level["annotation"]["ttft"]["formal_metric"] == "unchanged"
    assert level["annotation"]["ttft"]["availability"] == "estimated"


async def test_connections_seen_excludes_accepts_from_earlier_levels(monkeypatch):
    ledger = client_overhead._Ledger()
    ledger.add_connection()
    ledger.add_connection()
    started_ns = 1_000_000_000

    async def wave(trial, url, count, concurrency, ids):
        ledger.add_connection()
        results = []
        for _ in range(count):
            request_id = next(ids)
            ledger.add(request_id, started_ns, [50.0, 60.0, 70.0, 80.0])
            results.append((request_id, SimpleNamespace(
                status="succeeded",
                started_ns=started_ns,
                usage={"completion_tokens": 4},
                samples=[(started_ns + int((50 + offset * 10) * 1e6), 1, 1) for offset in range(4)],
            )))
        return results

    monkeypatch.setattr(client_overhead, "_wave", wave)
    level = await client_overhead.measure_level(None, "unused", ledger, 1, 2, map(str, count()))
    assert level["server"]["connections_seen"] == 2
    assert level["server"]["requests"] == 2
    assert level["failed"] == 0


@pytest.mark.parametrize("failure", ["transport", "usage", "missing_server", "partial_server"])
async def test_warmup_failures_invalidate_calibration_without_changing_measured_metrics(monkeypatch, failure):
    ledger = client_overhead._Ledger()
    started_ns = 1_000_000_000

    async def wave(trial, url, count, concurrency, ids):
        results = []
        for _ in range(count):
            request_id = next(ids)
            warmup = request_id == "0"
            result = SimpleNamespace(status="succeeded", error=None, started_ns=started_ns,
                usage={"completion_tokens": 4},
                samples=[(started_ns + (50 + index * 10) * 1_000_000, 1, 1) for index in range(4)])
            if warmup and failure == "transport":
                result.status, result.error = "failed", "TransportError"
            if warmup and failure == "usage":
                result.usage = {"completion_tokens": 3}
            if not (warmup and failure == "missing_server"):
                emits = [50.0, 60.0, 70.0, 80.0]
                ledger.add(request_id, started_ns, emits[:2] if warmup and failure == "partial_server" else emits)
            results.append((request_id, result))
        return results

    monkeypatch.setattr(client_overhead, "_wave", wave)
    level = await client_overhead.measure_level(None, "unused", ledger, 1, 2, map(str, count()))
    assert level["warmup_failed"] == 1
    assert len(level["warmup_failure_samples"]) == 1
    assert level["warmup_failure_samples"][0].startswith("0: ")
    assert level["failed"] == 0 and level["server"]["requests"] == 2
    assert level["client_ms"]["ttft"]["n"] == 2
    assert level["client_ms"]["ttft"]["mean_ms"] == 50
    assert level["client_ms"]["itl"]["n"] == 6
    assert level["client_ms"]["itl"]["mean_ms"] == 10
    assert not level["performance_gate"]["passed"]


@pytest.mark.parametrize("with_failure", [False, True])
async def test_ttft_phases_separate_dispatch_and_read_without_clamping_or_retiming(monkeypatch, with_failure):
    ledger = client_overhead._Ledger()
    started_ns = 1_000_000_000

    async def wave(trial, url, count, concurrency, ids):
        results = []
        timings = (("a", 12, 60, 70), ("b", 3, 50, 54))
        for request_id, origin_ms, emit_ms, read_ms in timings[:count]:
            emits = [emit_ms + 10 * index for index in range(4)]
            ledger.add(request_id, started_ns + origin_ms * 1_000_000, emits)
            results.append((request_id, SimpleNamespace(
                status="succeeded", started_ns=started_ns, usage={"completion_tokens": 4},
                samples=[(started_ns + (read_ms + 10 * index) * 1_000_000, 1, 1) for index in range(4)],
            )))
        if count > len(timings):
            results.append(("failed", SimpleNamespace(status="failed", error="transport failure")))
        return results

    monkeypatch.setattr(client_overhead, "_wave", wave)
    level = await client_overhead.measure_level(None, "unused", ledger, 1, 2 + with_failure, iter(()))
    phases = level["ttft_phase_ms"]
    assert level["failed"] == int(with_failure)
    assert all(phase["n"] == 2 for phase in phases.values())
    assert phases["request_start_to_mock_origin"]["mean_ms"] == 7.5
    assert phases["first_emit_marker_to_client_read"]["mean_ms"] == -0.5
    assert phases["first_emit_marker_to_client_read"]["min_ms"] == -2
    assert level["client_ms"]["ttft"]["mean_ms"] == 62
    assert level["error_vs_schedule_ms"]["ttft"]["mean_ms"] == 12
    assert not level["performance_gate"]["passed"]


@pytest.mark.parametrize("concurrency,ttft_error,itl_error,passed", [
    (1, 0.999, 0.999, True),
    (1, 1.0, 0.0, False),
    (1, 0.0, 1.0, False),
    (1000, 27.999, 27.999, True),
    (1000, 28.0, 0.0, False),
    (1000, 0.0, 28.0, False),
])
async def test_local_p50_budgets_preserve_measured_values(
    monkeypatch, concurrency, ttft_error, itl_error, passed,
):
    ledger = client_overhead._Ledger()
    started_ns = 1_000_000_000

    async def wave(trial, url, count, concurrency, ids):
        results = []
        for _ in range(count):
            request_id = next(ids)
            ledger.add(request_id, started_ns, [50.0, 60.0, 70.0, 80.0])
            results.append((request_id, SimpleNamespace(
                status="succeeded", started_ns=started_ns, usage={"completion_tokens": 4},
                samples=[
                    (started_ns + round((50 + ttft_error + index * (10 + itl_error)) * 1e6), 1, 1)
                    for index in range(4)
                ],
            )))
        return results

    monkeypatch.setattr(client_overhead, "_wave", wave)
    level = await client_overhead.measure_level(
        None, "unused", ledger, concurrency, 2, map(str, count()),
    )
    assert level["failed"] == 0
    assert level["performance_gate"]["passed"] is passed
    assert level["client_ms"]["ttft"]["p50_ms"] == pytest.approx(50 + ttft_error)
    assert level["client_ms"]["itl"]["p50_ms"] == pytest.approx(10 + itl_error)
    assert level["error_vs_schedule_ms"]["ttft"]["p50_ms"] == pytest.approx(ttft_error)
    assert level["error_vs_schedule_ms"]["itl"]["p50_ms"] == pytest.approx(itl_error)
    assert level["annotation"]["ttft"]["formal_metric"] == "unchanged"


@pytest.mark.parametrize("performance_passed", [False, True])
def test_calibration_cli_keeps_performance_verdict_and_report(monkeypatch, tmp_path, performance_passed):
    report = {
        "kind": "client-overhead-calibration-v2", "performance_passed": performance_passed,
        "levels": [{"failed": 0, "performance_gate": {"passed": performance_passed}}],
    }

    async def measured(concurrencies, requests):
        return report

    monkeypatch.setattr(client_overhead, "calibrate", measured)
    output = tmp_path / "calibration.json"
    assert main(["--concurrency", "1000", "--output", str(output)]) == int(not performance_passed)
    assert json.loads(output.read_text()) == report


def _remaining_client_connections(connections, rows):
    return [row for row in rows if ((row[0], row[1]), (row[2], row[3])) in connections]


@pytest.mark.parametrize("state", ["TIME_WAIT", "CLOSE_WAIT", "ESTABLISHED"])
def test_release_check_distinguishes_current_connection_from_old_destination(state):
    client, server = ("127.0.0.1", 50000), ("127.0.0.1", 31000)
    old = (*client, "127.0.0.1", 32000, "TIME_WAIT")
    peer = (*server, *client, "TIME_WAIT")
    current = (*client, *server, state)
    assert _remaining_client_connections({(client, server)}, [old, peer]) == []
    assert _remaining_client_connections({(client, server)}, [old, peer, current]) == [current]


@pytest.mark.parametrize("concurrency", [1, 1000])
async def test_calibration_releases_client_connections_after_peer_shutdown(monkeypatch, concurrency):
    _require_mock_listen_capacity(concurrency)
    peers = set()
    original = client_overhead._Mock._accept

    def accepted(server):
        original(server)
        peers.update((connection.sock.getpeername(), connection.sock.getsockname())
                     for connection in server._conns.values())

    monkeypatch.setattr(client_overhead._Mock, "_accept", accepted)
    requests = 8 if concurrency == 1 else 1000
    report = await calibrate([concurrency], requests=requests)
    level = report["levels"][0]
    details = json.dumps(report, indent=2)
    assert level["warmup_failed"] == 0, details
    assert level["failed"] == 0, details
    assert level["server"]["requests"] == requests, details
    assert len(peers) == concurrency
    # Match both endpoints: an old connection to another destination can retain
    # TIME_WAIT on the same client port. Current client TIME_WAIT still fails.
    async with asyncio.timeout(5):
        while True:
            _, _, rows = await asyncio.to_thread(_tcp_snapshot)
            if not _remaining_client_connections(peers, rows):
                break
            await asyncio.sleep(0.01)


@pytest.mark.parametrize("wake_delay_ns", [0, 2_000_000])
def test_mock_keeps_deadline_when_selector_wakes_late(monkeypatch, wake_delay_ns):
    now = 0

    def clock():
        nonlocal now
        sampled = now
        now += 1_000
        return sampled

    monkeypatch.setattr(client_overhead, "perf_counter_ns", clock)
    mock = client_overhead._Mock.__new__(client_overhead._Mock)
    deadline = 50_000_000
    mock._heap = [(deadline, 1, 1)]
    mock._conns = {1: SimpleNamespace(token=1, closed=False, blocked=False)}
    emitted = []
    mock._emit = lambda connection: emitted.append(now)
    for _ in range(3):
        timeout = mock._wait_timeout()
        if timeout:
            now += round(timeout * 1e9) + wake_delay_ns
        mock._fire()
        if emitted:
            break

    assert len(emitted) == 1
    assert 0 <= emitted[0] - deadline < 1_000_000


@pytest.mark.parametrize("tail_mode", ["immediate", "blocked", "failed"])
def test_mock_publishes_content_emits_before_terminal_bytes(monkeypatch, tail_mode):
    monkeypatch.setattr(client_overhead, "perf_counter_ns", lambda: 80_000_000)
    mock = client_overhead._Mock.__new__(client_overhead._Mock)
    mock.ledger = client_overhead._Ledger()
    mock._interest = mock._maybe_start = lambda conn: None
    conn = client_overhead._Conn(Mock(), 1)
    conn.request_id, conn.busy = "r0", True
    conn.next_frame = client_overhead.CONTENT_EVENTS
    conn.emits = [50.0, 60.0, 70.0]
    observed = []

    def flush(connection):
        assert connection.out == client_overhead._TAIL
        observed.append(mock.ledger.take()[0])
        if tail_mode == "failed":
            connection.closed = True
        elif tail_mode != "blocked" or len(observed) == 2:
            connection.out.clear()

    mock._flush = flush
    mock._after_frame(conn)
    assert observed[0] == {"r0": (0, [50.0, 60.0, 70.0, 80.0])}
    if tail_mode == "blocked":
        assert conn.blocked == "tail"
        mock._writable(conn)
        assert observed[1] == {}
    assert mock.ledger.take()[0] == {}
    if tail_mode == "failed":
        failed = SimpleNamespace(status="failed", error="TransportError")
        assert client_overhead._checked_intervals(failed, observed[0]["r0"]) == "TransportError"
    else:
        assert not conn.busy
