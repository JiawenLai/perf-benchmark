"""Optional external HTTP diagnostics; never a perf-benchmark qualification run."""
from __future__ import annotations

import argparse
import asyncio
from contextlib import contextmanager
import csv
from hashlib import sha256
import json
import math
import os
from pathlib import Path
import select
import signal
import subprocess
import sys
import time
import urllib.request
from xml.sax.saxutils import escape


async def request_bytes(size: int, chunks: int) -> bytes:
    """Reuse the actual benchmark payload and Executor request builder."""
    from benchmarks.client_saturation import make_session, payload_bytes
    from perf_benchmark.pipeline.contracts.executor import AttemptInput
    from perf_benchmark.pipeline.preparation.payloads import BlobStore
    from perf_benchmark.plugins.executor.openai_chat.request import build_chat_request

    store = BlobStore()
    body = None
    try:
        ref = store.append(payload_bytes(size))
        store.seal()
        session = make_session(ref, "trial", chunks, session_ordinal=0)
        value = AttemptInput.capture(session, session.turns[0], {}, attempt=1, payloads=store)
        spec = build_chat_request(value, {"base_url": "http://127.0.0.1:1", "model": "benchmark"},
                                  {"Content-Type": "application/json"})
        body = await spec.build_body(spec)
        return b"".join(body.segments)
    finally:
        if body is not None:
            body.release()
        store.close()


LOCUST_SCRIPT = r'''
import json, os, resource, time
from pathlib import Path
import gevent
from locust import FastHttpUser, task
from locust.env import Environment
import urllib.request
from importlib.metadata import version

cfg = json.loads(os.environ["EXTERNAL_LOAD_CONFIG"])
body = Path(cfg["body_path"]).read_bytes()
root = Path(cfg["output"])
window = None
counts = {"completed": 0, "failed": 0, "http_active_ns": 0, "all_completed": 0, "all_failed": 0}
class User(FastHttpUser):
    host = cfg["url"]
    connection_timeout = 10
    network_timeout = 10
    @task
    def request(self):
        started = time.perf_counter_ns()
        with self.client.post("/v1/chat/completions", data=body,
                headers={"Content-Type": "application/json"}, catch_response=True) as response:
            ended = time.perf_counter_ns()
            # Validate complete SSE only after HTTP collection. No TTFT/ITL claim.
            valid = response.status_code == 200
            try:
                frames = [json.loads(line[5:]) for line in response.content.splitlines()
                          if line.startswith(b"data:") and line != b"data: [DONE]"]
                outputs = [f for f in frames if f.get("choices") ==
                           [{"delta": {"content": "你abcdefg"}}]]
                valid &= len(outputs) == cfg["chunks"] and frames[-1]["usage"] == {
                    "prompt_tokens": 8, "completion_tokens": cfg["chunks"],
                    "total_tokens": 8 + cfg["chunks"]}
                valid &= response.content.rstrip().endswith(b"data: [DONE]")
            except Exception:
                valid = False
            if not valid:
                response.failure("fixture content/usage validation failed")
            counts["all_completed"] += 1
            counts["all_failed"] += not valid
            if window is not None:
                start, end = window["start"], window["end"]
                counts["http_active_ns"] += max(0, min(ended, end) - max(started, start))
                if start <= ended < end:
                    counts["completed"] += 1
                    counts["failed"] += not valid

env = Environment(user_classes=[User])
runner = env.create_local_runner()
runner.start(cfg["concurrency"], spawn_rate=max(100, cfg["concurrency"]))
deadline = time.monotonic() + 30
while runner.user_count != cfg["concurrency"]:
    if time.monotonic() > deadline:
        raise TimeoutError("Locust users did not spawn")
    gevent.sleep(.01)
request = urllib.request.Request(cfg["url"] + "/control/start",
    data=json.dumps({"warmup": cfg["warmup"], "duration": cfg["duration"]}).encode(),
    headers={"Content-Type": "application/json"})
window = json.load(urllib.request.urlopen(request, timeout=10))
(root / "window.json").write_text(json.dumps(window))
gevent.sleep(max(0, (window["start"] - time.perf_counter_ns()) / 1e9))
env.stats.reset_all()
cpu_start = time.process_time()
gevent.sleep(max(0, (window["end"] - time.perf_counter_ns()) / 1e9))
cpu_seconds = time.process_time() - cpu_start
stats = json.loads(json.dumps(env.stats.total.serialize()))
bucketed_p99 = env.stats.total.get_response_time_percentile(.99)
# Stop admitting tasks, then allow existing HTTP requests to finish.
env.stop_timeout = 15
runner.quit()
result = {"tool": "locust", "version": version("locust"), "counts": counts,
    "completed_rps": counts["completed"] / cfg["duration"],
    "http_time_weighted_concurrency": counts["http_active_ns"] / (cfg["duration"] * 1e9),
    "stats_at_window_end": stats, "bucketed_http_elapsed_p99_ms": bucketed_p99, "measurement_cpu_seconds": cpu_seconds,
    "process_peak_rss_raw": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
    "peak_rss_unit": "bytes" if os.sys.platform == "darwin" else "KiB"}
(root / "tool-result.json").write_text(json.dumps(result))
'''


def jmeter_plan(body: bytes, concurrency: int, seconds: float, url: str, output: Path, warmup: float, response: bytes) -> str:
    from urllib.parse import urlsplit
    peer = urlsplit(url)
    # Every user reaches this barrier before a single leader starts fixture warmup.
    gate = f"""
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit
import groovy.json.JsonOutput
import groovy.json.JsonSlurper
synchronized(props) {{
  if (props.get('external.ready') == null) {{
    props.put('external.ready', new CountDownLatch({concurrency}))
    props.put('external.started', new CountDownLatch(1))
  }}
}}
def ready = props.get('external.ready')
ready.countDown()
if (!ready.await(45, TimeUnit.SECONDS)) throw new IllegalStateException('users not ready')
synchronized(props) {{
  if (props.get('external.window') == null) {{
    def connection = new URL({json.dumps(url + '/control/start')}).openConnection()
    connection.setRequestMethod('POST'); connection.setDoOutput(true)
    connection.setConnectTimeout(10000); connection.setReadTimeout(10000)
    connection.setRequestProperty('Content-Type', 'application/json')
    long before = System.currentTimeMillis()
    connection.outputStream.withCloseable {{ it.write({json.dumps(json.dumps({'warmup': warmup, 'duration': seconds - warmup}))}.getBytes('UTF-8')) }}
    def window = new JsonSlurper().parse(connection.inputStream)
    long after = System.currentTimeMillis()
    window.start_epoch_ms = (before + after) / 2d + {warmup * 1000}
    window.end_epoch_ms = window.start_epoch_ms + {(seconds-warmup)*1000}
    window.alignment_uncertainty_ms = after - before
    window.proxy_properties = ['http.proxyHost', 'http.nonProxyHosts', 'java.net.useSystemProxies'].collectEntries {{ [(it): System.getProperty(it)] }}
    new File({json.dumps(str(output / 'window.json'))}).text = JsonOutput.toJson(window)
    props.put('external.window', window)
    props.put('external.expected', {json.dumps(response.decode())})
    props.get('external.started').countDown()
  }}
}}
if (!props.get('external.started').await(15, TimeUnit.SECONDS)) throw new IllegalStateException('window missing')
"""
    assertion = "if (prev.getResponseDataAsString() != props.get('external.expected')) { AssertionResult.setFailure(true); AssertionResult.setFailureMessage('fixture SSE bytes/usage mismatch') }"
    return f'''<?xml version="1.0" encoding="UTF-8"?>
<jmeterTestPlan version="1.2" properties="5.0" jmeter="5.6.3"><hashTree>
<TestPlan guiclass="TestPlanGui" testclass="TestPlan" testname="External diagnostic" enabled="true"/><hashTree>
<ThreadGroup guiclass="ThreadGroupGui" testclass="ThreadGroup" testname="Users" enabled="true">
<stringProp name="ThreadGroup.num_threads">{concurrency}</stringProp><stringProp name="ThreadGroup.ramp_time">0</stringProp>
<boolProp name="ThreadGroup.scheduler">false</boolProp><stringProp name="ThreadGroup.duration">{math.ceil(seconds)}</stringProp>
<stringProp name="ThreadGroup.on_sample_error">continue</stringProp>
<elementProp name="ThreadGroup.main_controller" elementType="LoopController"><boolProp name="LoopController.continue_forever">false</boolProp><intProp name="LoopController.loops">1</intProp></elementProp>
</ThreadGroup><hashTree>
<JSR223Sampler guiclass="TestBeanGUI" testclass="JSR223Sampler" testname="start barrier" enabled="true"><stringProp name="scriptLanguage">groovy</stringProp><stringProp name="cacheKey">external-start</stringProp><stringProp name="script">{escape(gate)}</stringProp></JSR223Sampler><hashTree/>
<RunTime guiclass="RunTimeGui" testclass="RunTime" testname="Load" enabled="true"><stringProp name="RunTime.seconds">{math.ceil(seconds + 1)}</stringProp></RunTime><hashTree>
<HTTPSamplerProxy guiclass="HttpTestSampleGui" testclass="HTTPSamplerProxy" testname="fixture" enabled="true">
<stringProp name="HTTPSampler.domain">{peer.hostname}</stringProp><stringProp name="HTTPSampler.port">{peer.port}</stringProp>
<stringProp name="HTTPSampler.protocol">http</stringProp><stringProp name="HTTPSampler.path">/v1/chat/completions</stringProp>
<stringProp name="HTTPSampler.method">POST</stringProp><boolProp name="HTTPSampler.use_keepalive">true</boolProp>
<boolProp name="HTTPSampler.postBodyRaw">true</boolProp><stringProp name="HTTPSampler.connect_timeout">10000</stringProp><stringProp name="HTTPSampler.response_timeout">10000</stringProp>
<elementProp name="HTTPsampler.Arguments" elementType="Arguments"><collectionProp name="Arguments.arguments">
<elementProp name="" elementType="HTTPArgument"><boolProp name="HTTPArgument.always_encode">false</boolProp><stringProp name="Argument.value">{escape(body.decode())}</stringProp><stringProp name="Argument.metadata">=</stringProp></elementProp>
</collectionProp></elementProp><stringProp name="HTTPSampler.contentEncoding">UTF-8</stringProp>
</HTTPSamplerProxy><hashTree>
<HeaderManager guiclass="HeaderPanel" testclass="HeaderManager" testname="JSON" enabled="true"><collectionProp name="HeaderManager.headers"><elementProp name="" elementType="Header"><stringProp name="Header.name">Content-Type</stringProp><stringProp name="Header.value">application/json</stringProp></elementProp></collectionProp></HeaderManager><hashTree/>
<JSR223Assertion guiclass="TestBeanGUI" testclass="JSR223Assertion" testname="complete SSE" enabled="true"><stringProp name="scriptLanguage">groovy</stringProp><stringProp name="cacheKey">external-content</stringProp><stringProp name="script">{escape(assertion)}</stringProp></JSR223Assertion><hashTree/>
</hashTree></hashTree></hashTree></hashTree></hashTree></jmeterTestPlan>'''


@contextmanager
def managed_process(command, log: Path, **kwargs):
    with log.open("w") as output:
        process = subprocess.Popen(command, stderr=output, start_new_session=True, **kwargs)
        try:
            yield process
        finally:
            if process.poll() is None:
                os.killpg(process.pid, signal.SIGTERM)
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    os.killpg(process.pid, signal.SIGKILL)
                    process.wait(timeout=5)


def control(url, path, value=None):
    data = None if value is None else json.dumps(value).encode()
    request = urllib.request.Request(url + path, data=data, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=10) as response:
        return json.load(response)


def jmeter_summary(path, start_ms, end_ms):
    completed = failed = active_ms = all_failed = all_completed = 0
    elapsed = []
    with path.open(newline="") as stream:
        for row in csv.DictReader(stream):
            all_failed += row["success"].lower() != "true"
            if row.get("label", "fixture") != "fixture":
                continue
            all_completed += 1
            start, duration = int(row["timeStamp"]), int(row["elapsed"])
            end = start + duration
            active_ms += max(0, min(end, end_ms) - max(start, start_ms))
            if start_ms <= end < end_ms:
                completed += 1
                failed += row["success"].lower() != "true"
                elapsed.append(duration)
    elapsed.sort()
    return {"completed": completed, "failed": failed, "all_completed": all_completed, "all_failed": all_failed,
            "completed_rps": completed / ((end_ms - start_ms) / 1000),
            "http_time_weighted_concurrency": active_ms / (end_ms - start_ms),
            "http_elapsed_p99_ms": elapsed[min(len(elapsed)-1, int(len(elapsed)*.99))] if elapsed else None}


def summarize_resources(samples, window):
    """Bounded online reducer: caller supplies a small sequence or generator."""
    first = last = previous = None
    cpu = 0.0
    rss_peak = count = missing = 0
    max_lag = max_collection = 0
    unseen_cpu = 0.0
    for sample in samples:
        if sample["at_ns"] < window["start"]:
            continue
        if last is not None and last["at_ns"] >= window["end"]:
            break
        count += 1
        first = first or sample
        last = sample
        rss_peak = max(rss_peak, sample["rss_bytes"])
        missing += len(sample["errors"])
        max_lag = max(max_lag, sample["lag_ns"])
        max_collection = max(max_collection, sample["collection_ns"])
        current = sample["cpu_by_process"]
        if previous is not None:
            for key, value in current.items():
                if key in previous:
                    cpu += max(0.0, value - previous[key])
                else:
                    unseen_cpu += value
        previous = current
    return {"requested_window": window, "samples": count, "cpu_seconds": cpu if count >= 2 else None,
            "sampled_tree_rss_peak_bytes": rss_peak if count else None,
            "actual_start_ns": first["at_ns"] if first else None,
            "actual_end_ns": last["at_ns"] if last else None,
            "start_lag_ns": first["at_ns"] - window["start"] if first else None,
            "end_lag_ns": last["at_ns"] - window["end"] if last else None,
            "max_sampling_lag_ns": max_lag, "max_collection_ns": max_collection,
            "missing_process_observations": missing, "new_process_initial_cpu_excluded_seconds": unseen_cpu,
            "interval_ms": 100,
            "semantics": "CPU deltas between actual boundary samples; includes end lag, excludes startup. Disappeared/new/inaccessible processes can undercount CPU. RSS is sampled simultaneous tree sum, not OS high-water mark."}


def monitor_tool(tool, output: Path, timeout: float):
    import psutil

    started = time.monotonic()
    root = psutil.Process(tool.pid)
    known = {tool.pid: root}
    window = None
    target = None
    raw_path = output / "resources.jsonl"
    last_at = None
    with raw_path.open("w") as raw:
        try:
            while True:
                now = time.perf_counter_ns()
                if time.monotonic() - started > timeout:
                    raise subprocess.TimeoutExpired(tool.args, timeout)
                if window is None:
                    try:
                        window = json.loads((output / "window.json").read_text())
                        target = window["start"]
                    except (FileNotFoundError, json.JSONDecodeError):
                        pass
                if window and now >= target and (last_at is None or last_at < window["end"]):
                    errors = []
                    try:
                        for process in root.children(recursive=True):
                            known.setdefault(process.pid, process)
                    except psutil.Error as exc:
                        errors.append({"pid": root.pid, "operation": "discover", "error": type(exc).__name__})
                    cpu_by_process = {}
                    rss = 0
                    for pid, process in list(known.items()):
                        try:
                            with process.oneshot():
                                identity = f"{pid}:{process.create_time()}"
                                times = process.cpu_times()
                                cpu_by_process[identity] = times.user + times.system
                                rss += process.memory_info().rss
                        except psutil.Error as exc:
                            errors.append({"pid": pid, "operation": "sample", "error": type(exc).__name__})
                            if isinstance(exc, psutil.NoSuchProcess):
                                known.pop(pid, None)
                    after = time.perf_counter_ns()
                    row = {"at_ns": after, "lag_ns": max(0, now-target), "collection_ns": after-now,
                           "cpu_by_process": cpu_by_process, "rss_bytes": rss, "errors": errors}
                    raw.write(json.dumps(row) + "\n")
                    raw.flush()
                    last_at = after
                    target = min(target + 100_000_000, window["end"])
                    if target < after:
                        target = min(after + 100_000_000, window["end"])
                if tool.poll() is not None:
                    break
                delay = .1 if target is None or (last_at and last_at >= window["end"]) else max(.001, min(.1, (target-time.perf_counter_ns())/1e9))
                time.sleep(delay)
        finally:
            raw.flush()
            with raw_path.open() as values:
                summary = summarize_resources((json.loads(line) for line in values), window or {"start": 0, "end": 0})
            (output / "resources.json").write_text(json.dumps(summary, indent=2))
    return summary


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tool", choices=("locust", "jmeter"), required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--locust-python", default=sys.executable)
    parser.add_argument("--jmeter", default="jmeter")
    parser.add_argument("--concurrency", type=int, default=1000)
    parser.add_argument("--chunks", type=int, default=4)
    parser.add_argument("--rate", type=float, default=20)
    parser.add_argument("--warmup", type=float, default=5)
    parser.add_argument("--duration", type=float, default=20)
    parser.add_argument("--payload-bytes", type=int, default=4096)
    args = parser.parse_args(argv)
    if (not all(math.isfinite(v) and v > 0 for v in
                (args.concurrency, args.chunks, args.rate, args.warmup, args.duration))
            or args.payload_bytes < 64):
        parser.error("positive load settings and payload-bytes >= 64 required")
    args.output = args.output.resolve()
    args.output.mkdir(parents=True, exist_ok=False)
    record = {"diagnostic_only": True, "formal_qualification_claim": False,
              "settings": {k: str(v) if isinstance(v, Path) else v for k, v in vars(args).items()},
              "limitations": ["Complete HTTP response timing only; no SSE TTFT/ITL or official pressure qualification.",
                "No Attempt/Turn persistence or exact Metrics formulas equivalent to perf-benchmark.",
                "No GIL attribution; process peak RSS includes startup and preparation.",
                "Locust validates every complete response after receipt, uses rounded percentile buckets, and reuses per-user connections.",
                "Request body SHA256 covers prepared outgoing bytes; fixture does not echo a received-body hash."]}
    try:
        body = asyncio.run(request_bytes(args.payload_bytes, args.chunks))
        body_path = args.output / "request.json"
        body_path.write_bytes(body)
        record.update(request_sha256=sha256(body).hexdigest(), request_bytes=len(body))
        fixture_source = Path(__file__).with_name("client_saturation_server.go")
        record["fixture_sha256"] = sha256(fixture_source.read_bytes()).hexdigest()
        record["harness_sha256"] = sha256(Path(__file__).read_bytes()).hexdigest()
        if args.tool == "locust":
            probe = [args.locust_python, "-c", "import locust; print(locust.__version__)"]
        else:
            probe = [args.jmeter, "--version", "-j", str(args.output / "version.log")]
        version = subprocess.run(probe, capture_output=True, text=True, timeout=30)
        record["version_probe"] = {"returncode": version.returncode, "stdout": version.stdout, "stderr": version.stderr}
        version.check_returncode()
        binary = args.output / "fixture"
        with (args.output / "build.log").open("w") as log:
            subprocess.run(["go", "build", "-mod=readonly", "-trimpath", "-o", str(binary), str(fixture_source)],
                           cwd=fixture_source.parent, stdout=log, stderr=log, check=True, timeout=120)
        with managed_process([str(binary), "-chunks", str(args.chunks), "-rate", str(args.rate)],
                             args.output / "fixture.log", stdout=subprocess.PIPE, text=True) as fixture:
            if not select.select([fixture.stdout], [], [], 15)[0]:
                raise TimeoutError("fixture startup")
            url = fixture.stdout.readline().strip()
            if not url.startswith("http://127.0.0.1:"):
                raise RuntimeError("invalid fixture address")
            from benchmarks.client_saturation import RawFramer
            preflight = urllib.request.Request(url + "/v1/chat/completions", data=body,
                                               headers={"Content-Type": "application/json"})
            with urllib.request.urlopen(preflight, timeout=15) as response:
                response_body = response.read()
            framing = RawFramer()
            framing.feed(response_body)
            framing.finish(args.chunks)
            record["preflight"] = {"validated": True, "usage": framing.usage,
                                   "response_sha256": sha256(response_body).hexdigest()}
            if args.tool == "locust":
                script = args.output / "locust_probe.py"
                script.write_text(LOCUST_SCRIPT)
                config = {**record["settings"], "url": url, "body_path": str(body_path)}
                command = [args.locust_python, str(script)]
                env = {**os.environ, "EXTERNAL_LOAD_CONFIG": json.dumps(config)}
            else:
                plan = args.output / "plan.jmx"
                plan.write_text(jmeter_plan(body, args.concurrency, args.warmup + args.duration, url,
                                           args.output, args.warmup, response_body))
                record["limitations"].append("JMeter aligns wall-clock samples to control-call midpoint; uncertainty is recorded. Entire response bytes must match preflight. Barrier samples excluded.")
                command = [args.jmeter, "-n", "-t", str(plan), "-l", str(args.output / "samples.csv"),
                           "-j", str(args.output / "jmeter.log"), "-Jjmeter.save.saveservice.output_format=csv",
                           "-Jjmeter.save.saveservice.print_field_names=true", "-Jjmeter.save.saveservice.timestamp_format=ms",
                           "-Jsampleresult.timestamp.start=true", "-Djava.net.useSystemProxies=false",
                           "-Dhttp.proxyHost=", "-Dhttps.proxyHost=", "-DsocksProxyHost=",
                           "-Dhttp.nonProxyHosts=localhost|127.*|[::1]"]
                env = os.environ.copy()
            record["command"] = command
            with (args.output / "tool.stdout").open("w") as output:
                with managed_process(command, args.output / "tool.stderr", stdout=output, env=env) as tool:
                    record["resources"] = monitor_tool(tool, args.output, args.warmup + args.duration + 90)
                    record["returncode"] = tool.returncode
                    if tool.returncode:
                        raise RuntimeError(f"{args.tool} exited {tool.returncode}")
            record["server"] = control(url, "/control/stats")
            if args.tool == "jmeter":
                window = json.loads((args.output / "window.json").read_text())
                record["fixture_window"] = window
                start_ms, end_ms = window["start_epoch_ms"], window["end_epoch_ms"]
            record["result"] = (json.loads((args.output / "tool-result.json").read_text()) if args.tool == "locust"
                                else jmeter_summary(args.output / "samples.csv", start_ms, end_ms))
            failures = (record["result"]["counts"]["all_failed"] if args.tool == "locust"
                        else record["result"]["all_failed"])
            if failures:
                raise RuntimeError(f"{failures} failed requests across the entire run")
    except Exception as exc:
        record["fatal"] = f"{type(exc).__name__}: {exc}"
    finally:
        (args.output / "result.json").write_text(json.dumps(record, indent=2))
    print(json.dumps(record))
    return int(bool(record.get("fatal")))


if __name__ == "__main__":
    raise SystemExit(main())
