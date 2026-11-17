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


def _ipv4_endpoint(value):
    address, separator, port = value.rpartition(".")
    if not separator:
        raise ValueError("invalid TCP endpoint")
    if address != "*":
        socket.inet_pton(socket.AF_INET, address)
    number = 0 if port == "*" else int(port)
    if not 0 <= number <= 65535:
        raise ValueError("invalid TCP port")
    return address, number


def _tcp_snapshot():
    """Read TCP state and IPv4 endpoints without changing socket state."""
    ipv4_ports, ipv4_rows = [], []
    if sys.platform == "linux":
        connections = psutil.net_connections(kind="tcp")
        states = Counter(item.status for item in connections)
        ipv4_ports = [(item.laddr.port, item.status) for item in connections
                      if item.family == socket.AF_INET and item.laddr]
        ipv4_rows = [(item.laddr.ip, item.laddr.port,
                      item.raddr.ip if item.raddr else "*", item.raddr.port if item.raddr else 0,
                      item.status) for item in connections
                     if item.family == socket.AF_INET and item.laddr and hasattr(item.laddr, "ip")]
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
                    local, number = _ipv4_endpoint(fields[3])
                    remote, remote_port = _ipv4_endpoint(fields[4])
                    ipv4_rows.append((local, number, remote, remote_port, fields[5]))
                    if number:
                        ipv4_ports.append((number, fields[5]))
    else:
        raise NotImplementedError("TCP snapshot supports Darwin and Linux")
    return states, ipv4_ports, ipv4_rows


def _port_visibility(rows, port_range):
    value = {"tcp_entries": len(rows), "states": dict(Counter(row[4] for row in rows)),
             "distinct_local_ports": len({row[1] for row in rows})}
    if port_range is not None:
        first, last = port_range
        selected = [row for row in rows if first <= row[1] <= last]
        value["ephemeral_range"] = [first, last]
        value["tcp_entries_in_range"] = len(selected)
        value["distinct_local_ports_in_range"] = len({row[1] for row in selected})
    return value


def _peer_snapshot(sockets, rows, port_range):
    """Post-failure visibility cannot prove allocator availability at connect time."""
    peers = sorted({tuple(item["requested_peer"][:2]) for item in sockets
                    if item.get("family") == socket.AF_INET and item.get("requested_peer")})
    value = []
    for address, port in peers:
        item = {"requested_peer": [address, port], "sample_started_ns": perf_counter_ns(),
                "scope": "post-failure TCP/IPv4 visibility; not allocator availability or selected source"}
        sources = {row[0] for row in rows or () if row[2:4] == (address, port)}
        for observed in sockets:
            if tuple(observed.get("requested_peer", ())[:2]) == (address, port):
                for key in ("initial_local", "local_before_close", "connected_local"):
                    local = observed.get(key)
                    if local and local[0] != "0.0.0.0":
                        sources.add(local[0])
        if sys.platform == "darwin":
            try:
                route = subprocess.run(["route", "-n", "get", "-inet", address],
                                       check=True, capture_output=True, text=True, timeout=2)
                fields = {}
                for line in route.stdout.splitlines():
                    key, separator, text = line.strip().partition(":")
                    if separator and key in {"destination", "gateway", "interface", "flags", "ifscope", "ifa"}:
                        fields[key] = text.strip()
                item["route"] = fields
                interface = fields.get("interface")
                if interface:
                    addresses = [entry.address for entry in psutil.net_if_addrs().get(interface, ())
                                 if entry.family == socket.AF_INET]
                    status = psutil.net_if_stats().get(interface)
                    item["route_interface"] = {"name": interface, "ipv4_addresses": addresses,
                                               "is_up": status.isup if status is not None else None}
                    sources.update(addresses)
            except Exception as error:
                item["route_inspection_error"] = type(error).__name__
        else:
            item["route_inspection_unavailable"] = "only Darwin route collection is implemented"
        if rows is None:
            item["tcp_visibility_unavailable"] = "TCP table collection failed"
        else:
            item["same_destination"] = _port_visibility(
                [row for row in rows if row[2:4] == (address, port)], port_range)
            item["source_visibility"] = [{"address": source,
                "same_destination": _port_visibility(
                    [row for row in rows if row[0] == source and row[2:4] == (address, port)], port_range),
                "local_and_wildcard": _port_visibility(
                    [row for row in rows if row[0] in {source, "*", "0.0.0.0"}], port_range)}
                for source in sorted(sources)]
        item["sample_finished_ns"] = perf_counter_ns()
        value.append(item)
    return value


def error_snapshot(sockets=()):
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
    ipv4_rows = None
    try:
        sample_started = perf_counter_ns()
        states, ipv4_ports, ipv4_rows = _tcp_snapshot()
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
        ipv4_rows = None
        value["socket_counts_error"] = type(error).__name__
    if sockets:
        try:
            value["requested_peer_visibility"] = _peer_snapshot(sockets, ipv4_rows, port_range)
        except Exception as error:
            value["requested_peer_inspection_error"] = type(error).__name__
    if sockets and sys.platform == "darwin":
        try:
            result = subprocess.run(["sysctl", "net.inet.ip.portrange", "net.inet.tcp.randomize_ports",
                                     "net.inet.tcp.msl"], check=True, capture_output=True,
                                    text=True, timeout=2)
            value["allocator_settings"] = dict(line.split(": ", 1) for line in result.stdout.splitlines())
        except Exception as error:
            value["allocator_settings_error"] = type(error).__name__
    value["finished_ns"] = perf_counter_ns()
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
            evidence["snapshot"] = await asyncio.to_thread(error_snapshot, list(sockets))
            for name, key in (("started", "at_ns"), ("finished", "finished_ns")):
                if key in evidence["snapshot"]:
                    evidence[f"snapshot_{name}_after_error_ns"] = evidence["snapshot"][key] - evidence["at_ns"]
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
