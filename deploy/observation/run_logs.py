"""Collect sanitized Kubernetes evidence for live perf-benchmark Run observers."""

import argparse
from datetime import datetime
from email.utils import parsedate_to_datetime
import fcntl
import gzip
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import time
from urllib.request import urlopen


BUDGET = 20 * 1024**3
LIMIT = 16 * 1024**2
FAILURES = (OSError, ValueError, KeyError, TypeError, IndexError, subprocess.SubprocessError)


def match_runs(targets, target, framework):
    runs = {}
    for path in targets.glob("*.engines.json"):
        try:
            with path.open("rb") as stream:
                registered = os.fstat(stream.fileno()).st_mtime
                entries = json.load(stream)
            for entry in entries:
                labels = entry["labels"]
                run = labels.get("benchmark_run_id", "")
                observer = labels.get("observer_id")
                if (
                    target in entry["targets"]
                    and labels.get("observer_replay") == "0"
                    and labels.get("benchmark_engine", framework) == framework
                    and re.fullmatch(r"run-(?:[0-9a-f]{12}|[0-9a-f]{32})", run)
                    and observer
                    and path.name == observer + ".engines.json"
                ):
                    runs[run] = dict(
                        observer_id=observer, registered=registered, signals={}, log_rows=0
                    )
        except FAILURES:
            continue
    return runs


def changed(state, name, uid, restarts):
    before = state.get(name)
    state[name] = [uid, restarts]
    return before is not None and before != state[name]


def prune(folder, now, budget=BUDGET):
    files = []
    for path in folder.glob("diagnostics-*.jsonl.gz"):
        match = re.fullmatch(r"diagnostics-(\d+)\.jsonl\.gz", path.name)
        if match and not path.is_symlink():
            files.append((int(match[1]), path, path.stat().st_size))
    size = sum(item[2] for item in files)
    for hour, path, length in sorted(files):
        if (hour + 1) * 3600 <= now - 7 * 86400 or size > budget:
            path.unlink()
            size -= length


def archive(folder, now, records):
    if not records:
        return
    content = gzip.compress(
        b"".join((json.dumps(record, separators=(",", ":")) + "\n").encode() for record in records),
        compresslevel=3,
    )
    if len(content) > BUDGET:
        raise ValueError("archive chunk exceeds budget")
    prune(folder, now, BUDGET - len(content))
    with (folder / ("diagnostics-%d.jsonl.gz" % (now // 3600))).open("ab") as out:
        out.write(content)


STAMP = re.compile(r"^(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d{1,9})?(?:Z|[+-]\d\d:\d\d)) ")
ANSI = re.compile(r"\x1b\[[0-9;]*m")
DP_ORDER = re.compile(
    r"Received stats for out-of-order\s+step\s+\((\d{1,16}),\s*(\d{1,16})\)\s+"
    r"from engine (\d{1,6})\s+\(expected\s*>\s*\((\d{1,16}),\s*(\d{1,16})\)\)"
)
LOG_PATTERNS = {
    "scheduler_exception": re.compile(r"\bScheduler hit an exception\b", re.I),
    "scheduler_watchdog": re.compile(r"\b(?:soft\s+)?scheduler(?:_\w+)? watchdog timeout\b", re.I),
    "collective_timeout": re.compile(
        r"Watchdog caught collective operation timeout|"
        r"\b(?:HCCL|NCCL)\b.{0,120}?\b(?:timed out|timeout (?:occurred|error|after))\b|"
        r"\b(?:ERROR|FATAL|CRITICAL)\b.{0,120}?\b(?:HCCL|NCCL) timeout(?:\s*:|$)",
        re.I,
    ),
    "decode_batch": re.compile(r"\bDecode batch,"),
    "prefill_batch": re.compile(r"\bPrefill batch,"),
}
FAULT_SIGNALS = ("scheduler_watchdog", "scheduler_exception", "collective_timeout")
SIGNALS = re.compile(
    r"\b(?:OutOfMemoryError|RuntimeError|ValueError|TypeError|AssertionError|EngineDeadError|"
    r"MemoryError|TimeoutError|ConnectionError|Traceback|Memory_Allocation_Failure|"
    r"ERR\d{5}|E[A-Z]\d{4}|HCCL|SDMA|OOMKilled|SIG(?:KILL|TERM|SEGV|ABRT)|"
    r"aclrtSynchronizeEvent|AclmdlRIExecuteAsync|EngineCore encountered a fatal error|"
    r"Failed to allocate memory|No available workers|unhealthy|timed out|"
    r"Worker_DP\d+_TP\d+(?:_EP\d+)?|EngineCore_DP\d+)\b",
    re.I,
)


def diagnostic(line):
    """Project known diagnostics only. Arbitrary messages, headers and source lines are discarded."""
    match = STAMP.match(line)
    if not match:
        return None
    body = ANSI.sub("", line[match.end() : match.end() + 4096])
    row = {"time": match[1]}
    level = re.search(r"\b(ERROR|WARN(?:ING)?|FATAL|CRITICAL|INFO|DEBUG)\b", body)
    if level:
        row["level"] = level[1]
    order = DP_ORDER.search(body)
    if order:
        wave, step, engine, last_wave, last_step = map(int, order.groups())
        row["dp_order"] = dict(
            wave=wave,
            step=step,
            engine=engine,
            last_wave=last_wave,
            last_step=last_step,
            step_lag=last_step - step if wave == last_wave else None,
        )
        row["signal"] = "dp_out_of_order"
    else:
        for name, pattern in LOG_PATTERNS.items():
            if pattern.search(body):
                row["signal"] = name
                break
    if "signal" in row:
        ranks = re.findall(r"\b(DP|TP|EP|PP)(\d{1,6})\b", body[:150])
        if ranks:
            row["ranks"] = {key.lower(): int(value) for key, value in ranks}
        for field, key in (("running", "running"), ("queue", "waiting")):
            found = re.search(r"#" + field + r"-req:\s*(\d{1,10})\b", body)
            if found:
                row[key] = int(found[1])
    tags = SIGNALS.findall(body)
    if tags:
        row["events"] = tags[:10]
    capacity = re.search(
        r"max seq len \((\d{1,12})\), \((\d{1,8}(?:\.\d+)?) GiB KV cache is needed, "
        r"which is larger than the available KV cache memory \((\d{1,8}(?:\.\d+)?) GiB\)",
        body,
    )
    if capacity:
        row["kv_capacity"] = {
            "max_model_len": int(capacity[1]),
            "needed_gib": float(capacity[2]),
            "available_gib": float(capacity[3]),
        }
    frame = re.search(r'([\w.-]{1,80}\.(?:py|cpp|rs|cc|h))(?::|", line )(\d{1,7})\b', body)
    if frame:
        row["frame"] = frame[1] + ":" + frame[2]
    for key, pattern in (
        ("device", r"\bDevice:\s*(\d{1,3})\b"),
        ("code", r"\berror code is (\d{4,9})\b"),
        ("status", r'\bstatus_code=(\d{3})\b|HTTP/[12]\.\d" (\d{3})\b'),
        ("latency", r"\blatency=(\d{1,12})\b"),
        ("rank", r"\bRankID:\s*(-?\d{1,5})\b"),
    ):
        found = re.search(pattern, body)
        if found:
            row[key] = int(found[found.lastindex])
    request = re.search(r'\brequest_id="?([a-zA-Z0-9_-]{8,100})\b', body)
    if request:
        row["request_hash"] = hashlib.sha256(request[1].encode()).hexdigest()[:20]
    endpoint = re.search(
        r"(?:uri=|GET |POST )(/v1/chat/completions|/health|/metrics|/v1/models)\b", body
    )
    if endpoint:
        row["endpoint"] = endpoint[1]
    if len(row) == 1 or (len(row) == 2 and row.get("level") in ("INFO", "DEBUG")):
        return None
    return row


def normalized_stamp(value):
    if not value:
        return ""
    suffix = value[19:]
    zone = "Z" if suffix.endswith("Z") else suffix[-6:]
    fraction = suffix[: -len(zone)].lstrip(".")
    return value[:19] + "." + fraction.ljust(9, "0") + zone


def ingest(folder, state, source, lines, now, counters=None, runs=None, previous=False):
    # The container timestamp is independent of the collector's clock. kubectl can
    # repeat the boundary second. Track the occurrence count also for equal stamps.
    last, count = state.get(source, ["", 0])
    last = normalized_stamp(last)
    stamp, occurrence = "", 0
    rows = []
    for line in lines:
        match = STAMP.match(line)
        if not match:
            continue
        current = normalized_stamp(match[1])
        occurrence = occurrence + 1 if current == stamp else 1
        stamp = current
        if stamp < last or (stamp == last and occurrence <= count):
            continue
        row = diagnostic(line)
        if row:
            instant = datetime.fromisoformat(current.replace("Z", "+00:00")).timestamp()
            row["run_ids"] = [
                run for run, data in (runs or {}).items() if instant >= data["registered"]
            ]
            if previous:
                row["previous"] = True
            rows.append(dict(row, source=source, collected=now))
    archive(folder, now, rows)
    for row in rows:
        for run in row["run_ids"]:
            runs[run]["log_rows"] += 1
    if counters is not None:
        for row in rows:
            if "signal" in row:
                key = row["signal"]
                counters[key] = counters.get(key, 0) + 1
                if not previous:
                    for run in row["run_ids"]:
                        signals = runs[run]["signals"]
                        signals[key] = signals.get(key, 0) + 1
    if (stamp, occurrence) > (last, count):
        state[source] = [stamp, occurrence]
    return len(rows)


def kube(ns, *args):
    return subprocess.check_output(
        ["/usr/bin/kubectl", "--request-timeout=12s", "-n", ns, *args],
        timeout=16,
        stderr=subprocess.DEVNULL,
    )


def pod_events(ns, uid, state):
    data = json.loads(
        kube(ns, "get", "events", "--field-selector", "involvedObject.uid=" + uid, "-o", "json")
    )
    known = state.setdefault("events", {})
    current = {}
    changed_events = []
    for event in data["items"]:
        if event["involvedObject"]["uid"] != uid:
            continue
        identity = event["metadata"]["uid"]
        count = event.get("series", {}).get("count", event.get("count", 1))
        current[identity] = count
        if known.get(uid, {}).get(identity) == count:
            continue
        reason = event.get("reason")
        if reason not in {
            "Killing",
            "Started",
            "Created",
            "Pulled",
            "Pulling",
            "BackOff",
            "Failed",
            "FailedMount",
            "FailedScheduling",
            "Unhealthy",
            "Evicted",
            "NodeNotReady",
            "OOMKilling",
            "Scheduled",
            "Preempting",
        }:
            reason = "Other"
        changed_events.append(
            {
                "reason": reason,
                "count": count,
                "warning": event.get("type") == "Warning",
                "time": event.get("series", {}).get("lastObservedTime")
                or event.get("lastTimestamp")
                or event.get("eventTime"),
            }
        )
    known[uid] = current
    return changed_events


def pod_logs(ns, pod, folder, state, now, worker="vllm", router="router", runs=None):
    name = pod["metadata"]["name"]
    uid = pod["metadata"]["uid"]
    status = next(s for s in pod["status"]["containerStatuses"] if s["name"] in (worker, router))
    container = status["name"]
    restarts = status["restartCount"]
    previous = status.get("lastState", {}).get("terminated", {})
    report = dict(
        pod=name,
        uid=uid,
        node=pod["spec"]["nodeName"],
        container=container,
        restarts=restarts,
        exit_code=previous.get("exitCode"),
        exited=previous.get("finishedAt"),
        changed=changed(state.setdefault("pods", {}), name, uid, restarts),
        rows=0,
        errors=[],
        signals={},
    )
    cursors = state.setdefault("cursors", {})
    finished = state.setdefault("finished", {})
    for back in [1, 0] if restarts else [0]:
        source = "%s-%s-%d" % (uid, container, restarts - back)
        if back and finished.get(uid) == source:
            continue
        args = ["logs", name, "-c", container, "--timestamps", "--limit-bytes=%d" % LIMIT]
        if back:
            args.append("--previous")
        if source in cursors:
            # Request the boundary second again. RFC3339Nano output has variable precision.
            args.append("--since-time=" + re.sub(r"\.\d+", "", cursors[source][0]))
        try:
            raw = kube(ns, *args)
            if len(raw) >= LIMIT:
                report["errors"].append("log_window_truncated")
                raw = raw.rpartition(b"\n")[0]
            elif back:
                report["previous_complete_read"] = True
            lines = raw.decode("utf-8", "replace").splitlines()
            counts = report.setdefault("previous_signals", {}) if back else report["signals"]
            report["rows"] += ingest(folder, cursors, source, lines, now, counts, runs, bool(back))
            if back and report.get("previous_complete_read"):
                finished[uid] = source
        except FAILURES as exc:
            report["errors"].append(("previous:" if back else "current:") + type(exc).__name__)
    return report


def clock_offset(url):
    start = time.time()
    with urlopen(url, timeout=3) as response:
        source = parsedate_to_datetime(response.headers["Date"]).timestamp()
    end = time.time()
    if end - start > 2:
        raise ValueError("slow time probe")
    return round(source - (start + end) / 2)


def save(path, data):
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(data, sort_keys=True) + "\n")
    temporary.replace(path)


def publish(targets, key, sample):
    # The benchmark container only needs numeric diagnostics, never the raw archive.
    with tempfile.NamedTemporaryFile(dir=targets, delete=False) as out:
        out.write(json.dumps(sample).encode())
    path = Path(out.name)
    path.chmod(0o644)
    path.replace(targets / ("run-logs-" + key + ".json"))


def collect(args):
    folder = args.root / "monitor" / "diagnostics"
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    with (folder / ".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        return sample_logs(args, folder)


def sample_logs(args, folder):
    targets = args.root / "targets"
    now = int(time.time())
    prune(folder, now)
    key = hashlib.sha256(args.target.encode()).hexdigest()
    checkpoint = folder / ("cursor-" + key + ".json")
    state = json.loads(checkpoint.read_bytes()) if checkpoint.exists() else {}
    runs = match_runs(targets, args.target, args.framework)
    for run, current in runs.items():
        before = state.get("runs", {}).get(run, {})
        if before.get("observer_id") == current["observer_id"]:
            current["signals"] = before["signals"]
    state["runs"] = runs
    sample = dict(
        target=args.target,
        framework=args.framework,
        collected=now,
        runs=runs,
        engines=args.engines,
        device=args.device,
        cards=args.cards,
    )
    if not runs:
        save(checkpoint, {})
        (targets / ("run-logs-" + key + ".json")).unlink(missing_ok=True)
        return sample
    report = dict(**sample, pods=[], alerts=[], retention_days=7, budget_bytes=BUDGET)
    alerts = report["alerts"]
    clocks = report["clock_offsets"] = {}
    for name, url in (
        ("device", "http://" + args.device + "/metrics" if args.device else None),
        ("router", args.router_health),
    ):
        if not url:
            continue
        try:
            offset = clock_offset(url)
            clocks[name + "_clock_offset_seconds"] = offset
            if abs(offset) > 5:
                alerts.append("clock_skew:" + name)
        except FAILURES:
            alerts.append("clock_unavailable:" + name)
    try:
        pods = json.loads(kube(args.namespace, "get", "pods", "-l", args.selector, "-o", "json"))[
            "items"
        ]
        for pod in pods:
            try:
                item = pod_logs(
                    args.namespace,
                    pod,
                    folder,
                    state,
                    now,
                    args.engine_container,
                    args.router_container,
                    runs,
                )
                report["pods"].append(item)
                for signal in item["signals"]:
                    if signal in FAULT_SIGNALS:
                        alerts.append(signal + ":" + item["pod"])
                if item["changed"]:
                    alerts.append("restart_or_replacement:" + item["pod"])
                if item["errors"]:
                    alerts.append("log_gap:" + item["pod"])
                try:
                    item["events"] = pod_events(args.namespace, item["uid"], state)
                    if any(event["warning"] for event in item["events"]):
                        alerts.append("pod_warning:" + item["pod"])
                except FAILURES as exc:
                    alerts.append("events:" + type(exc).__name__ + ":" + item["pod"])
            except FAILURES + (StopIteration,) as exc:
                alerts.append("pod:" + type(exc).__name__)
        for container in filter(None, (args.engine_container, args.router_container)):
            uids = sorted(r["uid"] for r in report["pods"] if r["container"] == container)
            if not uids:
                alerts.append("missing:" + container)
            elif state.get(container, uids) != uids:
                alerts.append("membership_changed:" + container)
            if uids:
                state[container] = uids
    except FAILURES as exc:
        alerts.append("kubernetes:" + type(exc).__name__)

    pods = report["pods"]
    sample.update(
        clocks,
        log_errors=sum(len(p["errors"]) for p in pods)
        + sum(a.startswith(("missing:", "kubernetes:", "pod:", "events:")) for a in alerts),
        pod_restarts=sum(int(p["changed"]) for p in pods),
        pod_warnings=sum(e["warning"] for p in pods for e in p.get("events", ())),
    )
    archive(folder, now, [report])
    save(checkpoint, state)
    publish(targets, key, sample)
    if alerts:
        print(json.dumps({"collected": now, "alerts": alerts}), flush=True)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--namespace", required=True)
    parser.add_argument("--selector", required=True)
    parser.add_argument("--target", required=True)
    parser.add_argument("--framework", choices=("vllm", "sglang"), default="vllm")
    parser.add_argument("--engine-container")
    parser.add_argument("--router-container", default="router")
    parser.add_argument("--device")
    parser.add_argument("--router-health")
    parser.add_argument("--cards", type=int, default=0)
    parser.add_argument("--engines", type=int, required=True)
    os.umask(0o077)
    args = parser.parse_args()
    args.engine_container = args.engine_container or args.framework
    if args.engines < 1 or args.cards < 0 or bool(args.device) != bool(args.cards):
        parser.error("use positive --engines and specify --device and positive --cards together")
    if args.engine_container == args.router_container:
        parser.error("worker and router container names must differ")
    collect(args)


if __name__ == "__main__":
    main()
