"""Small intrusive control-connection probe; never performance qualification.

Keep an existing fixture listening while creating fresh HTTP clients. Every failed
connection is retained and stops the probe; no retry can turn it into success.
"""
from __future__ import annotations

import argparse
import asyncio
from collections import Counter
import errno
import json
from pathlib import Path
import socket
import subprocess
import sys
from time import perf_counter_ns

import aiohttp
import psutil


class RecordedSocket(socket.socket):
    def __init__(self, family, kind, protocol, evidence):
        super().__init__(family, kind, protocol)
        self.evidence = evidence
        evidence.update(family=family, kind=kind, protocol=protocol,
                        created_fd=self.fileno())
        try:
            evidence["initial_local"] = self.getsockname()
        except Exception as error:
            evidence["initial_local_error"] = type(error).__name__

    def close(self):
        if self.fileno() >= 0:
            # Do not consume SO_ERROR: that would change connector behaviour.
            try:
                self.evidence["local_before_close"] = self.getsockname()
            except Exception as error:
                self.evidence["local_before_close_error"] = type(error).__name__
            try:
                self.evidence["peer_before_close"] = self.getpeername()
            except Exception as error:
                self.evidence["peer_before_close"] = None
                self.evidence["peer_before_close_error"] = type(error).__name__
        super().close()


def error_snapshot():
    """Keep local availability and counts, never unrelated connection details."""
    value = {"at_ns": perf_counter_ns()}
    try:
        value["process_fd_count"] = psutil.Process().num_fds()
    except Exception as error:
        value["fd_inspection_error"] = type(error).__name__
    try:
        value["ipv4_source_addresses"] = sorted({address.address
            for addresses in psutil.net_if_addrs().values() for address in addresses
            if address.family == socket.AF_INET})
    except Exception as error:
        value["source_inspection_error"] = type(error).__name__
    port_range = None
    try:
        if sys.platform == "linux":
            raw_range = Path("/proc/sys/net/ipv4/ip_local_port_range").read_text()
        elif sys.platform == "darwin":
            raw_range = subprocess.run(
                ["sysctl", "-n", "net.inet.ip.portrange.first", "net.inet.ip.portrange.last"],
                check=True, capture_output=True, text=True, timeout=2).stdout
        else:
            raise NotImplementedError("Ephemeral port range supports Darwin and Linux")
        first, last = map(int, raw_range.split())
        if not 1 <= first <= last <= 65535:
            raise ValueError("invalid ephemeral port range")
        port_range = first, last
        value["ephemeral_port_range"] = [first, last]
    except Exception as error:
        value["ephemeral_port_usage_error"] = type(error).__name__
    try:
        sample_started = perf_counter_ns()
        ipv4_ports = []
        if sys.platform == "linux":
            connections = psutil.net_connections(kind="tcp")
            states = Counter(item.status for item in connections)
            ipv4_ports = [(item.laddr.port, item.status) for item in connections
                          if item.family == socket.AF_INET and item.laddr]
        elif sys.platform == "darwin":
            result = subprocess.run(["netstat", "-an", "-p", "tcp"], check=True,
                                    capture_output=True, text=True, timeout=2)
            states = Counter()
            for line in result.stdout.splitlines():
                fields = line.split()
                if fields and fields[0] in {"tcp4", "tcp6"}:
                    if len(fields) < 6:
                        raise ValueError("incomplete TCP snapshot row")
                    states[fields[5]] += 1
                    if fields[0] == "tcp4":
                        _, separator, port = fields[3].rpartition(".")
                        if not separator:
                            raise ValueError("invalid local TCP endpoint")
                        if port != "*":
                            number = int(port)
                            if not 0 <= number <= 65535:
                                raise ValueError("invalid local TCP port")
                            ipv4_ports.append((number, fields[5]))
        else:
            raise NotImplementedError("TCP snapshot supports Darwin and Linux")
        value["system_tcp_states"] = dict(states)
        if port_range is not None:
            first, last = port_range
            selected = [(port, state) for port, state in ipv4_ports if first <= port <= last]
            distinct = len({port for port, _ in selected})
            value["system_tcp_ipv4_ephemeral_ports"] = {
                "scope": "system TCP/IPv4 local-port visibility, not allocator availability",
                "sample_started_ns": sample_started, "sample_finished_ns": perf_counter_ns(),
                "range": [first, last], "range_size": last - first + 1,
                "tcp_entries_in_range": len(selected), "distinct_local_ports": distinct,
                "distinct_local_port_fraction": distinct / (last - first + 1),
                "states": dict(Counter(state for _, state in selected)),
            }
    except Exception as error:
        value["socket_counts_error"] = type(error).__name__
    return value


def make_socket_factory(evidence):
    def create(address):
        family, kind, protocol, _, peer = address
        row = {"requested_peer": peer}
        evidence.append(row)
        return RecordedSocket(family, kind, protocol, row)
    return create


async def request_start_window(control, url, *, warmup, duration, sockets):
    """Make one start request, preserving its failure and diagnostic evidence."""
    target = url + "/control/start"
    try:
        async with control.post(target, json={"warmup": warmup, "duration": duration}) as response:
            response.raise_for_status()
            if sockets:
                try:
                    transport = response._protocol.transport
                    sockets[-1]["connected_local"] = transport.get_extra_info("sockname")
                    sockets[-1]["connected_peer"] = transport.get_extra_info("peername")
                except Exception as error:
                    sockets[-1]["transport_inspection_error"] = type(error).__name__
            return await response.json()
    except (aiohttp.ClientError, OSError) as error:
        original = error.os_error if isinstance(error, aiohttp.ClientConnectorError) else error
        evidence = {"operation": "POST /control/start", "url": target,
                    "at_ns": perf_counter_ns(), "sockets": list(sockets),
                    "original_errno": getattr(original, "errno", None)}
        try:
            evidence["snapshot"] = await asyncio.to_thread(error_snapshot)
        except Exception as snapshot_error:
            evidence["snapshot"] = {"collection_error": type(snapshot_error).__name__}
        error.benchmark_startup_connection = evidence
        raise


async def probe_startup(url: str, attempts: int):
    if not 1 <= attempts <= 512:
        raise ValueError("attempts must be between 1 and 512")
    report = {"scope": "fresh control HTTP connections; intrusive diagnostics only",
              "url": url, "requested_attempts": attempts, "attempts": [], "success": True}
    for index in range(attempts):
        row = {"ordinal": index + 1, "started_ns": perf_counter_ns(), "sockets": []}

        try:
            async with aiohttp.ClientSession(
                connector=aiohttp.TCPConnector(socket_factory=make_socket_factory(row["sockets"])),
                timeout=aiohttp.ClientTimeout(total=3),
            ) as client:
                row["window"] = await request_start_window(
                    client, url, warmup=.01, duration=.01, sockets=row["sockets"])
        except (OSError, aiohttp.ClientError, TimeoutError) as error:
            original = error.os_error if isinstance(error, aiohttp.ClientConnectorError) else error
            number = getattr(original, "errno", None)
            row["error"] = {"type": type(error).__name__, "message": str(error),
                            "errno": number, "errno_name": errno.errorcode.get(number)}
            row["startup_connection"] = getattr(error, "benchmark_startup_connection", None)
            report["success"] = False
        row["finished_ns"] = perf_counter_ns()
        report["attempts"].append(row)
        if not report["success"]:
            break
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("url", help="already-listening independent fixture base URL")
    parser.add_argument("--attempts", type=int, default=128)
    parser.add_argument("--loop", choices=("asyncio", "uvloop"), default="uvloop")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args(argv)
    if not 1 <= args.attempts <= 512:
        parser.error("attempts must be between 1 and 512")
    if args.output.exists():
        parser.error("output exists; choose a new report path")
    if args.loop == "uvloop":
        import uvloop
        report = uvloop.run(probe_startup(args.url.rstrip("/"), args.attempts))
    else:
        report = asyncio.run(probe_startup(args.url.rstrip("/"), args.attempts))
    report["loop"] = args.loop
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps({"success": report["success"], "attempts": len(report["attempts"]),
                      "error": report["attempts"][-1].get("error"), "output": str(args.output)}))
    return int(not report["success"])


if __name__ == "__main__":
    raise SystemExit(main())
