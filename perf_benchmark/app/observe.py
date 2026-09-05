"""Standalone/Host-spawned observation process; SQLite remains read-only."""

import argparse
import asyncio
from contextlib import suppress
from pathlib import Path
from typing import cast
from perf_benchmark.pipeline.contracts.saver import SaverPlugin
import socket
import sys
from time import monotonic, time

import orjson
import yaml

from perf_benchmark.core.observation import ObservationSettings


async def serve(args, settings):
    from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
    from prometheus_client import CollectorRegistry, start_http_server
    import psutil
    from perf_benchmark.plugins import create_registry
    from perf_benchmark.runtime.observation_export import ResultObserver, SpanQueue, Telemetry

    source = orjson.loads(args.saver_config) if args.saver_config else {
        "plugin": "sqlite", "settings": {"path": str(args.database)},
    }
    if not isinstance(source, dict) or not isinstance(source.get("plugin"), str) or not isinstance(source.get("settings"), dict):
        raise ValueError("saver config must contain plugin and settings")
    plugin = cast(SaverPlugin, create_registry().bind("saver", source["plugin"], source["settings"]).plugin)
    reader = await asyncio.to_thread(plugin.open_reader, str(args.database.resolve()))
    registry = CollectorRegistry()
    telemetry = Telemetry(registry)
    http, thread = start_http_server(settings.port, addr=settings.host, registry=registry)
    exporter = OTLPSpanExporter(endpoint=settings.otlp_endpoint, timeout=2)
    spans = SpanQueue(exporter, telemetry)
    observer = ResultObserver(telemetry, spans, settings)
    channel = socket.socket(fileno=args.control_fd) if args.control_fd is not None else None
    if channel:
        channel.setblocking(False)
    sender = asyncio.create_task(spans.run())
    deadline = None
    last_sample = last_control = monotonic()
    processes = {"observer": psutil.Process()}
    if args.parent_pid:
        processes["benchmark"] = psutil.Process(args.parent_pid)
    for process in processes.values():
        process.cpu_percent()
    cursor = None
    next_read = 0.0
    caught_up = ready = False
    try:
        while True:
            if channel:
                while True:
                    try:
                        packet = orjson.loads(channel.recv(4096))
                    except BlockingIOError:
                        break
                    if packet.get("stop") and deadline is None:
                        deadline = monotonic() + 10
                    if "lag_seconds" in packet:
                        last_control = monotonic()
                        telemetry.resources.labels("benchmark", "loop_lag_seconds").set(packet["lag_seconds"])
                        telemetry.resources.labels("benchmark", "notifications_dropped").set(packet["dropped"])
                        for name, values in packet["writers"].items():
                            for metric, value in values.items():
                                telemetry.resources.labels(name, metric).set(value)
            if monotonic() - last_sample >= 1:
                last_sample = monotonic()
                for name, process in tuple(processes.items()):
                    try:
                        cpu, rss = await asyncio.to_thread(lambda p=process: (p.cpu_percent(), p.memory_info().rss))
                        telemetry.resources.labels(name, "cpu_percent").set(cpu)
                        telemetry.resources.labels(name, "rss_bytes").set(rss)
                    except psutil.Error:
                        telemetry.resources.remove(name, "cpu_percent")
                        telemetry.resources.remove(name, "rss_bytes")
                        del processes[name]
                        if name == "benchmark" and deadline is None:
                            deadline = monotonic() + 10
                telemetry.resources.labels("benchmark", "state_age_seconds").set(monotonic() - last_control)
                if caught_up:
                    telemetry.retire_trials()
            if monotonic() < next_read:
                await asyncio.sleep(min(0.1, next_read - monotonic()))
                continue
            page = await asyncio.to_thread(reader.read_changes, cursor, settings.page_size)
            observer.consume(page)
            cursor = page.cursor
            caught_up = cursor.sequence == page.high_watermark
            telemetry.ready.set(caught_up)
            telemetry.progress.set(cursor.sequence)
            telemetry.backlog.set(page.high_watermark - cursor.sequence)
            telemetry.resources.labels("observer", "trace_pending_spans").set(spans.count)
            telemetry.resources.labels("observer", "estimated_trace_bytes").set(spans.bytes)
            telemetry.updated.set(time())
            if caught_up and not ready:
                print("ready", flush=True)
                ready = True
            if deadline is not None and monotonic() >= deadline and caught_up:
                break
            if caught_up:
                next_read = monotonic() + settings.poll_seconds
            else:
                await asyncio.sleep(0)
    finally:
        spans.closing = True
        with suppress(TimeoutError):
            async with asyncio.timeout(4):
                await asyncio.shield(sender)
        sender.cancel()
        with suppress(asyncio.CancelledError):
            await sender
        await asyncio.to_thread(exporter.shutdown)
        await asyncio.to_thread(http.shutdown)
        http.server_close()
        await asyncio.to_thread(thread.join, 1)
        if channel:
            channel.close()
    return 3 if spans.incomplete or spans.count else 0


def main(argv=None):
    parser = argparse.ArgumentParser(prog="perf-benchmark observe")
    parser.add_argument("database", type=Path)
    parser.add_argument("--config", type=Path)
    parser.add_argument("--settings", default="{}", help=argparse.SUPPRESS)
    parser.add_argument("--saver-config", help=argparse.SUPPRESS)
    parser.add_argument("--control-fd", type=int, help=argparse.SUPPRESS)
    parser.add_argument("--parent-pid", type=int, help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    try:
        raw = yaml.safe_load(args.config.read_text()) if args.config else orjson.loads(args.settings)
        settings = ObservationSettings.parse(raw)
        return asyncio.run(serve(args, settings))
    except KeyboardInterrupt:
        return 0
    except Exception as exc:
        # Startup errors go to the Host handshake without leaking endpoint credentials.
        print(f"observer failed: {type(exc).__name__}", flush=True)
        return 2


if __name__ == "__main__":
    sys.exit(main())
