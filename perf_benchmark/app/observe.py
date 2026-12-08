"""Standalone/Host-spawned observation process; SQLite remains read-only."""

import argparse
import asyncio
from contextlib import AsyncExitStack, ExitStack, suppress
import math
import os
from pathlib import Path
from typing import cast
from perf_benchmark.pipeline.contracts.saver import SaverPlugin
import socket
import signal
import sys
from time import monotonic, time

import orjson
import yaml
from aiohttp import ClientError, ClientSession, ClientTimeout, DummyCookieJar, TCPConnector, web

from perf_benchmark.core.observation import ObservationSettings
from perf_benchmark.integrations.diagnostic_queries import MetricQuery, read_instant_samples, shared_gpu_matchers
from perf_benchmark.integrations.device_metrics import ASCEND, DCGM, DEVICE_GAUGES, device_identity
from perf_benchmark.pipeline.resources import finish_task, own
from perf_benchmark.runtime.observation_discovery import DiscoveryRegistration


PROCESS_METRICS = ("cpu_percent", "rss_bytes")


def _gpu_field(*, reason="no_sample", point=None):
    field = {"value": None, "sample_at_ms": None, "sample_time_basis": "prometheus_sample",
             "availability": "unknown", "reason": reason}
    if point is not None:
        field.update({name: point[name] for name in ("value", "sample_at_ms", "availability", "reason")})
        if field["availability"] != "available":
            field["value"] = None
        elif time() * 1000 - field["sample_at_ms"] > 15_000:
            field.update(availability="stale", reason="stale_sample")
    elif reason != "no_sample":
        field["availability"] = "unavailable"
    return field


async def _gpu_samples(snapshot, run_id: str, base_url: str, client, *, shared_gpu: tuple[str, ...] = ()) -> None:
    gpu = {"state": "unavailable", "devices": [], "reasons": {}}
    if shared_gpu:
        gpu["scope"] = "shared_device"
    try:
        matchers = (shared_gpu_matchers(shared_gpu) if shared_gpu else
                    f'benchmark_run_id={orjson.dumps(run_id).decode()},observer_replay="0",job="gpu"')
        queries = tuple(MetricQuery(metric, f"{metric}{{{matchers}}}") for metric in DEVICE_GAUGES)
        rows = await read_instant_samples(client, base_url, queries, at_ms=int(time() * 1000))
        devices, instances = {}, {}
        reasons = gpu["reasons"]
        for row in rows:
            labels = row["labels"]
            identity, uuid, reason = device_identity(row["metric"], labels)
            if shared_gpu and identity.target not in shared_gpu:
                reason = "invalid_identity"
            if reason:
                reasons[reason] = reasons.get(reason, 0) + 1
                continue
            if shared_gpu:
                instances.setdefault(identity.target, set()).add(identity.instance)
            device = devices.setdefault(identity, {"uuids": set(), "candidates": {}})
            if uuid:
                device["uuids"].add(uuid)
            field = DEVICE_GAUGES[row["metric"]].field
            device["candidates"].setdefault(field, []).append(row["points"][0])
        output = []
        for identity, device in sorted(devices.items()):
            conflicting = len(device["uuids"]) > 1 or (shared_gpu and len(instances[identity.target]) > 1)
            fields = {}
            gauges = ASCEND if identity.id_label == "id" else DCGM
            for gauge in gauges.values():
                points = device["candidates"].get(gauge.field, [])
                reason = ("invalid_identity" if conflicting else
                          "unmatched_sample" if len(points) > 1 and all(point["reason"] == "unmatched_sample" for point in points) else
                          "duplicate_series" if len(points) > 1 else None)
                fields[gauge.field] = _gpu_field(reason=reason) if reason else _gpu_field(point=points[0]) if points else _gpu_field()
            view = {"instance": identity.instance, identity.id_label: identity.number,
                    "uuid": next(iter(device["uuids"])) if len(device["uuids"]) == 1 else None,
                    "fields": fields}
            if shared_gpu:
                view["gpu_target_id"] = identity.target
            output.append(view)
        states = [field["availability"] for device in output for field in device["fields"].values()]
        state = "available" if "available" in states else "stale" if "stale" in states else "unavailable"
        gpu.update(state=state if output or reasons else "no_samples", devices=output)
    except (ClientError, OSError, TimeoutError, ValueError, KeyError, TypeError, IndexError):
        gpu["reasons"] = {"query_failed": 1}
    snapshot.gpu = gpu


async def _gpu_loop(snapshot, run_id: str, base_url: str, *, shared_gpu: tuple[str, ...] = ()) -> None:
    async with ClientSession(timeout=ClientTimeout(total=3), connector=TCPConnector(limit=1, limit_per_host=1),
                             cookie_jar=DummyCookieJar()) as client:
        while True:
            await _gpu_samples(snapshot, run_id, base_url, client, shared_gpu=shared_gpu)
            await asyncio.sleep(5)


class ProcessSampler:
    """Sample the host and its workers externally; the observer is a separate resource group."""

    def __init__(self, parent_pid, display_pid=None):
        import psutil

        self.psutil = psutil
        self.observer = psutil.Process()
        self.parent = psutil.Process(parent_pid) if parent_pid else None
        self.display_pid = display_pid
        self.previous = {}

    def sample(self):
        started, now, previous = time() * 1000, monotonic(), {}
        groups = {"observer": self._sample_group([self.observer], now, previous)}
        alive = True
        if self.parent is not None:
            try:
                alive = self.parent.is_running()
            except self.psutil.NoSuchProcess:
                alive = False
            except self.psutil.Error:
                pass  # An unconfirmed parent exit must not stop observation.
        if self.parent is None or not alive:
            reason = "replay" if self.parent is None else "parent_exited"
            for name in ("benchmark", "workers"):
                groups[name] = self._missing_group("not_applicable", [reason])
        else:
            groups["benchmark"] = self._sample_group([self.parent], now, previous)
            try:
                workers = [process for process in self.parent.children(recursive=True)
                           if process.pid not in {self.observer.pid, self.display_pid}]
            except self.psutil.Error as exc:
                groups["workers"] = self._missing_group("unavailable", ["enumeration_failed", self._reason(exc)])
            else:
                groups["workers"] = self._sample_group(workers, now, previous)
        inputs = [groups[name] for name in ("benchmark", "workers")]
        membership = "known" if all(group["membership"] == "known" for group in inputs) else inputs[1]["membership"]
        total = {"membership": membership, "expected_processes": sum(group["expected_processes"] for group in inputs)
                 if membership == "known" else None, "metrics": {}}
        for metric in PROCESS_METRICS:
            items = [group["metrics"][metric] for group in inputs]
            available = all(item["availability"] == "available" for item in items)
            total["metrics"][metric] = {"value": sum(item["value"] for item in items) if available else None,
                "availability": "available" if available else "unavailable",
                "reasons": sorted({reason for item in items for reason in item["reasons"]}),
                "observed_processes": sum(item["observed_processes"] for item in items)}
        groups["benchmark_total"] = total
        self.previous = previous
        return {"sample_started_at_ms": started, "sample_finished_at_ms": time() * 1000, "groups": groups}, alive

    def _reason(self, error):
        if isinstance(error, self.psutil.AccessDenied):
            return "access_denied"
        if isinstance(error, self.psutil.NoSuchProcess):
            return "process_exited"
        return "sampling_failed"

    @staticmethod
    def _missing_group(membership, reasons):
        return {"membership": membership, "expected_processes": None, "metrics": {
            name: {"value": None, "availability": "unavailable", "reasons": list(reasons), "observed_processes": 0}
            for name in PROCESS_METRICS}}

    def _sample_group(self, processes, now, previous):
        values = {name: [] for name in PROCESS_METRICS}
        reasons = {name: set() for name in PROCESS_METRICS}
        for process in processes:
            try:
                with process.oneshot():
                    identity = process.pid, process.create_time()
                    try:
                        times = process.cpu_times()
                        elapsed_cpu = times.user + times.system
                        before = self.previous.get(identity)
                        if math.isfinite(elapsed_cpu):
                            previous[identity] = elapsed_cpu, now
                        if not math.isfinite(elapsed_cpu):
                            reasons["cpu_percent"].add("invalid_cpu_interval")
                        elif before is None:
                            reasons["cpu_percent"].add("initial_sample")
                        elif now <= before[1] or elapsed_cpu < before[0]:
                            reasons["cpu_percent"].add("invalid_cpu_interval")
                        else:
                            values["cpu_percent"].append((elapsed_cpu - before[0]) / (now - before[1]) * 100)
                    except self.psutil.Error as exc:
                        reasons["cpu_percent"].add(self._reason(exc))
                    try:
                        values["rss_bytes"].append(process.memory_info().rss)
                    except self.psutil.Error as exc:
                        reasons["rss_bytes"].add(self._reason(exc))
            except self.psutil.Error as exc:
                for errors in reasons.values():
                    errors.add(self._reason(exc))
        metrics = {}
        for name in PROCESS_METRICS:
            available = len(values[name]) == len(processes) and not reasons[name]
            metrics[name] = {"value": sum(values[name]) if available else None,
                             "availability": "available" if available else "unavailable",
                             "reasons": sorted(reasons[name]), "observed_processes": len(values[name])}
        return {"membership": "known", "expected_processes": len(processes), "metrics": metrics}


def discovery_targets(settings, run_id, port, identity, *, replay):
    labels = {"benchmark_run_id": run_id, "observer_id": identity,
              "observer_replay": str(int(replay))}
    groups = {"benchmark": [{
        "targets": [f"{settings.advertise_host}:{port}"],
        "labels": {**labels, "service_name": "perf-benchmark"},
    }]}
    for kind in ("engines", "gpu", "profiles"):
        groups[kind] = []
        # Replay exposes saved benchmark results, not current remote service state.
        for target in (() if replay else getattr(settings.targets, kind)):
            target_labels = {**labels, "service_name": target.service_name,
                             "__scheme__": target.scheme}
            if kind != "profiles":
                target_labels["__metrics_path__"] = target.metrics_path
            for key in ("engine", "model", "version"):
                if value := getattr(target, key):
                    target_labels["benchmark_" + key] = value
            groups[kind].append({"targets": [target.address], "labels": target_labels})
    return groups


async def serve(args, settings):
    from perf_benchmark.plugins import create_registry

    source = orjson.loads(args.saver_config) if args.saver_config else {
        "plugin": "sqlite", "settings": {"path": str(args.database)},
    }
    if not isinstance(source, dict) or not isinstance(source.get("plugin"), str) or not isinstance(source.get("settings"), dict):
        raise ValueError("saver config must contain plugin and settings")
    plugin = cast(SaverPlugin, create_registry().bind("saver", source["plugin"], source["settings"]).plugin)
    with ExitStack() as leases:
        if source["plugin"] == "sqlite":
            from perf_benchmark.plugins.saver.sqlite.archive import reader_lease

            await finish_task(asyncio.create_task(asyncio.to_thread(
                leases.enter_context, reader_lease(args.database),
            )))
        reader = await finish_task(asyncio.create_task(asyncio.to_thread(plugin.open_reader, str(args.database.resolve()))))
        return await _serve_reader(args, settings, reader)


async def _serve_reader(args, settings, reader):
    from prometheus_client import CollectorRegistry, start_http_server
    from perf_benchmark.integrations.observation_export import ResultObserver, SpanQueue, Telemetry, sampled_output_span

    registry = CollectorRegistry()
    telemetry = Telemetry(registry)
    telemetry.replay.set(args.parent_pid is None)
    http, thread = start_http_server(settings.port, addr=settings.host, registry=registry)
    exporter = spans = None
    if settings.trace_mode != "benchmark":
        if settings.trace_export:
            from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
            from perf_benchmark.integrations.observation_otlp import OtlpHttpSession

            # Credential providers own their sessions, including authentication and TLS adapters.
            options = {}
            if not (os.environ.get("OTEL_PYTHON_EXPORTER_OTLP_HTTP_CREDENTIAL_PROVIDER")
                    or os.environ.get("OTEL_PYTHON_EXPORTER_OTLP_HTTP_TRACES_CREDENTIAL_PROVIDER")):
                options["session"] = OtlpHttpSession(telemetry.http_attempt_failures)
                telemetry.http_attempt_diagnostics_available.set(1)
            exporter = OTLPSpanExporter(endpoint=settings.otlp_endpoint, timeout=2, **options)
        spans = SpanQueue(exporter, telemetry, slow_rate=settings.slow_spans_per_second)
    observer = ResultObserver(telemetry, spans, settings, replay=args.parent_pid is None)
    snapshot = observer.snapshot
    shared_gpu = settings.targets.shared_gpu
    has_gpu = bool(settings.targets.gpu or shared_gpu)
    snapshot.gpu = {"state": "waiting" if has_gpu else "not_configured", "devices": []}
    if shared_gpu:
        snapshot.gpu["scope"] = "shared_device"
    snapshot_server = None
    gpu_task = None
    diagnostics_task = None
    if args.snapshot_socket:
        async def read_snapshot(_request):
            return web.Response(body=orjson.dumps(snapshot.view()), content_type="application/json",
                                headers={"Cache-Control": "no-store"})
        app = web.Application()
        app.router.add_get("/snapshot", read_snapshot)
        snapshot_server = web.AppRunner(app, access_log=None)
        await snapshot_server.setup()
        await web.UnixSite(snapshot_server, args.snapshot_socket).start()
    channel = socket.socket(fileno=args.control_fd) if args.control_fd is not None else None
    if channel:
        channel.setblocking(False)
    sender = asyncio.create_task(spans.run()) if spans is not None else None
    deadline = None
    last_sample = last_control = monotonic()
    sampler = ProcessSampler(args.parent_pid, args.display_pid)
    initial, _ = await asyncio.to_thread(sampler.sample)
    snapshot.resource_sample(initial)
    telemetry.resources.replace_process_samples(initial)
    registration = DiscoveryRegistration(settings.discovery_dir, args.registration_id)
    run_id = None
    cursor = None
    next_read = 0.0
    caught_up = ready = False

    async def cleanup():
        snapshot_cleanup_failed = registration_cleanup_failed = False
        for task in (gpu_task, diagnostics_task):
            if task is not None:
                task.cancel()
                with suppress(asyncio.CancelledError):
                    await task
        if snapshot_server is not None:
            await snapshot_server.cleanup()
            try:
                Path(args.snapshot_socket).unlink(missing_ok=True)
            except OSError as exc:
                snapshot_cleanup_failed = True
                print(f"Observer snapshot cleanup failed: {type(exc).__name__}", file=sys.stderr)
        try:
            await asyncio.to_thread(registration.remove)
        except OSError as exc:
            registration_cleanup_failed = True
            print(f"Observer discovery cleanup failed: {type(exc).__name__}", file=sys.stderr)
        if spans is not None and sender is not None:
            await spans.finish(sender)
        await asyncio.to_thread(http.shutdown)
        http.server_close()
        await asyncio.to_thread(thread.join, 1)
        if channel:
            summary = {'complete': caught_up and (spans is None or not spans.incomplete and spans.count == 0),
                       'commit_revision': cursor.revision if cursor else None}
            if registration_cleanup_failed:
                summary['registration_cleanup_failed'] = True
            if snapshot_cleanup_failed:
                summary['snapshot_cleanup_failed'] = True
            totals = {name: 0.0 for name in ('trace_dropped','trace_export_failures','trace_exported_spans',
                                           'trace_processed_spans','trace_processed_request_spans','trace_sampled_out',
                                           'trace_unavailable','otlp_http_attempt_failures')}
            for metric in registry.collect():
                for sample in metric.samples:
                    if sample.name == 'perf_benchmark_otlp_http_attempt_diagnostics_available':
                        summary['otlp_http_attempt_diagnostics_available'] = bool(sample.value)
                    if sample.name in {'perf_benchmark_trace_dropped_total','perf_benchmark_trace_export_failures_total',
                                       'perf_benchmark_trace_exported_spans_total','perf_benchmark_trace_processed_spans_total',
                                       'perf_benchmark_trace_processed_request_spans_total',
                                       'perf_benchmark_trace_sampled_out_total','perf_benchmark_trace_unavailable_total',
                                       'perf_benchmark_otlp_http_attempt_failures_total'}:
                        key = sample.name + ':' + sample.labels.get('reason','')
                        if 'status_code' in sample.labels:
                            key += ':' + sample.labels['status_code']
                        summary[key] = sample.value
                        totals[sample.name.removeprefix('perf_benchmark_').removesuffix('_total')] += sample.value
            summary.update(totals)
            with suppress(BlockingIOError, OSError):
                channel.send(orjson.dumps({'diagnostic_summary': summary}))
            channel.close()

    async with AsyncExitStack() as resources:
        own(resources, cleanup)
        while True:
            if channel:
                while True:
                    try:
                        packet = orjson.loads(channel.recv(32768))
                    except BlockingIOError:
                        break
                    if 'commit_revision' in packet:
                        next_read = 0.0
                    if 'sampled_output' in packet:
                        if spans is None or settings.trace_mode != "debug":
                            telemetry.dropped.labels('output_mode_disabled').inc()
                        else:
                            try:
                                sample = packet['sampled_output']
                                if sample['run_id'] != snapshot.run_id:
                                    raise ValueError('output trace belongs to another Run')
                                spans.offer(sampled_output_span(sample, observer.builder.clock), False)
                            except (ValueError, TypeError, KeyError):
                                telemetry.dropped.labels('invalid_output_diagnostic').inc()
                    if packet.get("stop"):
                        stop_at = monotonic() + (0 if packet.get("cancelled") else 10)
                        deadline = min(deadline, stop_at) if deadline is not None else stop_at
                        next_read = 0.0
                    if "lag_seconds" in packet:
                        last_control = monotonic()
                        snapshot.diagnostic(packet, time())
                        for kind, count in packet.get("output_messages", {}).items():
                            telemetry.resources.set_diagnostic_value("benchmark", "output_messages_" + kind, count)
                        telemetry.resources.set_diagnostic_value("benchmark", "loop_lag_seconds", packet["lag_seconds"])
                        telemetry.resources.set_diagnostic_value("benchmark", "notifications_dropped", packet["dropped"])
                        for name, values in packet["writers"].items():
                            if name == "load":
                                telemetry.update_load(values)
                                continue
                            for metric, value in values.items():
                                telemetry.resources.set_diagnostic_value(name, metric, value)
            if monotonic() - last_sample >= 1:
                last_sample = monotonic()
                samples, parent_alive = await asyncio.to_thread(sampler.sample)
                snapshot.resource_sample(samples)
                telemetry.resources.replace_process_samples(samples)
                if not parent_alive and deadline is None:
                    deadline = monotonic() + 10
                    next_read = 0.0
                telemetry.resources.set_diagnostic_value("benchmark", "state_age_seconds", monotonic() - last_control)
                if caught_up:
                    telemetry.retire_trials()
            if monotonic() < next_read:
                await asyncio.sleep(min(0.1, next_read - monotonic()))
                continue
            page = await finish_task(asyncio.create_task(asyncio.to_thread(
                reader.read_updates, cursor, settings.page_size,
            )))
            if run_id is None and page.updates:
                run_id = page.updates[0].run_id
            await observer.consume(page)
            cursor = page.cursor
            snapshot.revision = cursor.revision
            snapshot.pending_commits = page.commit_revision - cursor.revision
            snapshot.updated_at = time()
            caught_up = page.caught_up
            telemetry.ready.set(caught_up)
            telemetry.progress.set(cursor.revision)
            telemetry.backlog.set(page.commit_revision - cursor.revision)
            telemetry.resources.set_diagnostic_value("observer", "trace_pending_spans", spans.count if spans else 0)
            telemetry.resources.set_diagnostic_value("observer", "estimated_trace_bytes", spans.bytes if spans else 0)
            telemetry.updated.set(time())
            if caught_up and not ready:
                if run_id is None:
                    raise ValueError("Observer database has no Run identity")
                targets = discovery_targets(
                    settings, run_id, http.server_port, registration.identity, replay=args.parent_pid is None,
                )
                # Cancellation must join the filesystem worker before removing its registrations.
                await finish_task(asyncio.create_task(asyncio.to_thread(registration.publish, targets)))
                if args.parent_pid is not None and settings.targets.engines:
                    from perf_benchmark.integrations.run_diagnostics import ENGINE_FIELDS, RunDiagnostics

                    engines = {(t.address, t.engine): t for t in settings.targets.engines
                               if not t.engine or t.engine in ENGINE_FIELDS}
                    if engines:
                        probe = RunDiagnostics(run_id, registration.identity, settings.discovery_dir,
                                               engines.values(), args.prometheus_url)
                        registry.register(probe)
                        diagnostics_task = asyncio.create_task(probe.poll())
                print(orjson.dumps({"status": "ready", "run_id": run_id, "port": http.server_port}).decode(), flush=True)
                ready = True
                if has_gpu and args.snapshot_socket and args.parent_pid is not None:
                    gpu_task = asyncio.create_task(_gpu_loop(
                        snapshot, run_id, args.prometheus_url.rstrip("/"), shared_gpu=shared_gpu,
                    ))
            if deadline is not None and monotonic() >= deadline and caught_up:
                break
            if caught_up:
                next_read = monotonic() + settings.poll_seconds
                if deadline is not None:
                    next_read = min(next_read, deadline)
            else:
                await asyncio.sleep(0)
    return 3 if spans is not None and (spans.incomplete or spans.count) else 0


def main(argv=None):
    parser = argparse.ArgumentParser(prog="perf-benchmark observe")
    parser.add_argument("database", type=Path)
    parser.add_argument("--config", type=Path)
    parser.add_argument("--settings", default="{}", help=argparse.SUPPRESS)
    parser.add_argument("--saver-config", help=argparse.SUPPRESS)
    parser.add_argument("--control-fd", type=int, help=argparse.SUPPRESS)
    parser.add_argument("--registration-id", help=argparse.SUPPRESS)
    parser.add_argument("--parent-pid", type=int, help=argparse.SUPPRESS)
    parser.add_argument("--snapshot-socket", help=argparse.SUPPRESS)
    parser.add_argument("--display-pid", type=int, help=argparse.SUPPRESS)
    parser.add_argument("--prometheus-url", default=os.environ.get(
        "PERF_OBSERVATION_PROMETHEUS_URL", "http://127.0.0.1:9090"), help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    try:
        raw = yaml.safe_load(args.config.read_text()) if args.config else orjson.loads(args.settings)
        settings = ObservationSettings.parse(raw, base_dir=args.config.resolve().parent if args.config else None)
        async def run():
            task = asyncio.current_task()
            assert task is not None
            asyncio.get_running_loop().add_signal_handler(signal.SIGTERM, task.cancel)
            try:
                return await serve(args, settings)
            except asyncio.CancelledError:
                return 0
        return asyncio.run(run())
    except KeyboardInterrupt:
        return 0
    except Exception as exc:
        # Startup errors go to the Host handshake without leaking endpoint credentials.
        print(f"observer failed: {type(exc).__name__}", flush=True)
        return 2


if __name__ == "__main__":
    sys.exit(main())
