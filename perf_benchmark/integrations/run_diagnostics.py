"""Live Run diagnostics. Executed by the Observer, never the request process."""

import asyncio
import hashlib
import json
import math
from pathlib import Path
import re
import time
from urllib.parse import urlencode
from urllib.request import urlopen


def read_json(url):
    with urlopen(url, timeout=5) as response:
        data = response.read(4 * 1024**2 + 1)
    if len(data) > 4 * 1024**2:
        raise ValueError("oversized response")
    return json.loads(data)


# SGLang's scheduler publishes decode work separately from completed-request usage.
ENGINE_FIELDS = {
    "vllm": ("engine", "num_requests_running", "num_requests_waiting", "generation_tokens_total"),
    "sglang": ("dp_rank", "num_running_reqs", "num_queue_reqs", "realtime_tokens_total"),
}
LATENCIES = {
    "ttft_mean_ms": "time_to_first_token_seconds",
    "itl_mean_ms": "inter_token_latency_seconds",
}


def window(row, now):
    if not row:
        return None
    points = row["values"]
    if (
        len(points) < 2
        or not 0 <= now - points[-1][0] <= 15
        or any(not 0 < b[0] - a[0] <= 10 for a, b in zip(points, points[1:]))
    ):
        return None
    values = [float(p[1]) for p in points]
    if not all(math.isfinite(v) and v >= 0 for v in values):
        return None
    return [p[0] for p in points], values


def delta(values):
    if any(b < a for a, b in zip(values, values[1:])):
        return None
    return values[-1] - values[0]


def latency(fields, base, now):
    total = fields.get(base + "_sum")
    count = fields.get(base + "_count")
    if not total or not count:
        return None

    def labels(row):
        return {k: v for k, v in row["metric"].items() if k != "__name__"}

    left, right = window(total, now), window(count, now)
    if not left or not right or left[0] != right[0] or labels(total) != labels(count):
        return None
    seconds, observations = delta(left[1]), delta(right[1])
    return seconds * 1000 / observations if seconds is not None and observations else None


def rank_report(fields, now, framework):
    _, running, waiting, counter = ENGINE_FIELDS[framework]
    result = {name: latency(fields, metric, now) for name, metric in LATENCIES.items()}
    result.update(progress="unavailable", tokens_per_second=None)
    active, queued, tokens = (window(fields.get(key), now) for key in (running, waiting, counter))
    result["running"] = active[1][-1] if active else None
    result["waiting"] = queued[1][-1] if queued else None
    if not active or not tokens or active[0] != tokens[0]:
        return result
    increment = delta(tokens[1])
    if increment is None:
        result["progress"] = "reset"
    else:
        result["tokens_per_second"] = increment / (tokens[0][-1] - tokens[0][0])
        if tokens[0][-1] - tokens[0][0] < 120:
            return result
        result["progress"] = (
            "progress" if increment else ("stalled" if min(active[1]) > 0 else "idle")
        )
    return result


def engine_report(series, now, framework, expected):
    rank_label, running, waiting, counter = ENGINE_FIELDS[framework]
    groups = {}
    unranked = {}
    histograms = {base + suffix for base in LATENCIES.values() for suffix in ("_sum", "_count")}
    for row in series:
        metric = row["metric"]
        prefix, _, key = metric["__name__"].partition(":")
        if (
            prefix != framework
            or metric.get("priority")
            or metric.get("observer_replay", "0") != "0"
        ):
            continue
        if key not in (running, waiting, counter) and key not in histograms:
            continue
        if key == "realtime_tokens_total" and metric.get("mode") != "decode":
            continue
        rank = metric.get(rank_label, "unlabelled")
        if rank != "unlabelled" and not re.fullmatch(r"[0-9]{1,6}", rank):
            continue
        if key in histograms and rank == "unlabelled":
            unranked[key] = None if key in unranked else row
            continue
        # Refuse to combine series from different workers, models or tensor-parallel ranks.
        identity = tuple(
            metric.get(k)
            for k in ("instance", "model_name", "tp_rank", "pp_rank", "moe_ep_rank", "engine_type")
        )
        fields = groups.setdefault((rank, identity), {})
        fields[key] = None if key in fields else row
    ranks = {}
    for (rank, _), fields in groups.items():
        if running not in fields and counter not in fields:
            continue
        if rank in ranks:
            ranks[rank] = {"progress": "unavailable"}
        else:
            ranks[rank] = rank_report(fields, now, framework)
    states = {r["progress"] for r in ranks.values()}
    if (
        expected is None
        or not ranks
        or len(ranks) != expected
        or (expected > 1 and "unlabelled" in ranks)
        or "unavailable" in states
    ):
        state = "unavailable"
    elif "reset" in states:
        state = "reset"
    elif "stalled" in states:
        state = "partial_stall" if "progress" in states else "stalled"
    else:
        state = "progress" if "progress" in states else "idle"
    service_latency = {
        key.split("_")[0]: latency(unranked, base, now) for key, base in LATENCIES.items()
    }
    return {
        "progress": state,
        "ranks": ranks,
        "framework": framework,
        "service_latency_ms": service_latency,
    }


CARD_FIELDS = (
    "hbm_used_memory",
    "hbm_total_memory",
    "utilization",
    "power",
    "temperature",
    "health_status",
)


def missing_cards(series, now, count):
    missing = {}
    for field in CARD_FIELDS:
        ids = []
        for row in series:
            if row["metric"]["__name__"] != "npu_chip_info_" + field:
                continue
            t, value = row["values"][-1]
            if 0 <= now - t <= 15 and math.isfinite(float(value)):
                ids.append(row["metric"]["id"])
        gaps = [i for i in range(count) if ids.count(str(i)) != 1]
        if gaps:
            missing[field] = gaps
    return missing


LOG_SIGNALS = ("dp_out_of_order", "scheduler_watchdog", "scheduler_exception", "collective_timeout")
ERRORS = (OSError, KeyError, TypeError, ValueError, IndexError, AttributeError, OverflowError)


def host_sample(directory, target, run, observer, now):
    """Read only the public numeric projection, never container logs or Kubernetes credentials."""
    key = hashlib.sha256(target.address.encode()).hexdigest()
    path = Path(directory) / ("run-logs-" + key + ".json")
    try:
        with path.open("rb") as stream:
            data = json.loads(stream.read(1024**2))
        if data["target"] != target.address or data["framework"] not in ENGINE_FIELDS:
            return {}
        if target.engine and data["framework"] != target.engine:
            return {}
        sample = data["runs"][run]
        if sample["observer_id"] != observer or not 0 <= now - data["collected"] <= 90:
            return {}
        return dict(data, **sample)
    except ERRORS:
        return {}


def identify(series, target, host):
    framework = target.engine or host.get("framework")
    if not framework:
        detected = {
            r["metric"]["__name__"].partition(":")[0]
            for r in series
            if r["metric"].get("instance") == target.address
        } & ENGINE_FIELDS.keys()
        if len(detected) != 1:
            return None
        framework = detected.pop()
    return framework


def observations(series, target, host, now, framework):
    rows = [row for row in series if row["metric"].get("instance") == target.address]
    expected = target.dp_size or host.get("engines")
    report = engine_report(rows, now, framework, expected)
    state = report["progress"]
    if state in ("stalled", "partial_stall", "idle", "progress"):
        yield "generation_stalled", "", int(state == "stalled")
        yield "partial_stall", "", int(state == "partial_stall")
    for rank, row in report["ranks"].items():
        for field in ("running", "waiting", "tokens_per_second", *LATENCIES):
            if row.get(field) is not None:
                yield "dp_" + field, rank, row[field]
        if row["progress"] in ("stalled", "idle", "progress"):
            yield "dp_stalled", rank, int(row["progress"] == "stalled")
    for field, value in report["service_latency_ms"].items():
        if value is not None:
            yield "service_" + field + "_mean_ms", "", value
    if not host:
        return
    for key in (
        "log_rows",
        "log_errors",
        "pod_restarts",
        "pod_warnings",
        "device_clock_offset_seconds",
        "router_clock_offset_seconds",
    ):
        if key in host:
            yield key, "", host[key]
    yield "log_sample_unixtime", "", host["collected"]
    if not host.get("log_errors"):
        for key in LOG_SIGNALS:
            yield key + "_total", "", host["signals"].get(key, 0)
    if host.get("device"):
        gpu = [r for r in series if r["metric"].get("instance") == host["device"] and r["values"]]
        gaps = missing_cards(gpu, now + host.get("device_clock_offset_seconds", 0), host["cards"])
        yield "missing_card_fields", "", sum(map(len, gaps.values()))
        if gpu:
            yield "device_age_seconds", "", max(now - r["values"][-1][0] for r in gpu)


class RunDiagnostics:
    """One bounded engine query and an optional device query per live Observer."""

    def __init__(self, run, observer, directory, targets, prom):
        self.run = run
        self.observer = observer
        self.directory = directory
        self.targets = tuple(targets)
        self.prom = prom.rstrip("/")
        self.snapshot = (0, ())

    def query(self, device):
        names = []
        frameworks = {target.engine for target in self.targets}
        for framework in sorted(ENGINE_FIELDS if "" in frameworks else frameworks):
            fields = list(ENGINE_FIELDS[framework][1:])
            fields.extend(base + "_(sum|count)" for base in LATENCIES.values())
            names.append(framework + ":(" + "|".join(fields) + ")")
        scope = f'benchmark_run_id={json.dumps(self.run)},observer_id={json.dumps(self.observer)},observer_replay="0"'
        selector = '{%s,job="inference",__name__=~"%s"}[135s]' % (scope, "|".join(names))
        rows = read_json(self.prom + "/api/v1/query?" + urlencode({"query": selector}))["data"][
            "result"
        ]
        if device:
            selector = '{%s,job="gpu",__name__=~"npu_chip_info_(%s)"}[135s]' % (
                scope,
                "|".join(CARD_FIELDS),
            )
            try:
                rows.extend(
                    read_json(self.prom + "/api/v1/query?" + urlencode({"query": selector}))[
                        "data"
                    ]["result"]
                )
            except ERRORS:
                pass
        return rows

    def refresh(self):
        now = time.time()
        hosts = [host_sample(self.directory, t, self.run, self.observer, now) for t in self.targets]
        try:
            rows = self.query(any(h.get("device") for h in hosts))
        except ERRORS:
            rows = []
        result = []
        for target, host in zip(self.targets, hosts):
            try:
                framework = identify(rows, target, host)
                if not framework:
                    continue
                for name, rank, value in observations(rows, target, host, time.time(), framework):
                    if isinstance(value, (int, float)) and math.isfinite(value):
                        result.append((name, [target.address, framework, rank], value))
            except ERRORS:
                continue
        self.snapshot = (now, result)

    async def poll(self):
        while True:
            await asyncio.to_thread(self.refresh)
            await asyncio.sleep(30)

    def collect(self):
        from prometheus_client.core import GaugeMetricFamily

        captured, samples = self.snapshot
        if not 0 <= time.time() - captured <= 90:
            return
        families = {}
        for name, labels, value in samples:
            if name not in families:
                families[name] = GaugeMetricFamily(
                    "perf_benchmark_inference_" + name,
                    "Live inference diagnostic: " + name,
                    labels=["engine_instance", "framework", "dp_rank"],
                )
            families[name].add_metric(labels, value)
        yield from families.values()
