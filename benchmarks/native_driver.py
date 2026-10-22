"""Diagnostic native submit loop; no Engine, Scheduler, Metrics or Saver.

The request body and command match the production fixture. Python still drives
submit/result/settled; this is not a Rust-only throughput claim.
"""
import asyncio
from dataclasses import asdict
from hashlib import sha256
from time import perf_counter_ns

from perf_benchmark import _native
from perf_benchmark.pipeline.contracts.executor import AttemptPlan


def driver(runtime, prepared, result, args):
    spec = prepared.spec
    body = b"".join(prepared.body.segments)
    result.body_sizes.add(len(body))
    result.first_body_sha256 = sha256(body).hexdigest()
    command = dict(url=spec.url, method=spec.method, notify_start=False,
                   expectations=spec.response_expectations,
                   headers={"Content-Type": prepared.body.content_type, **spec.headers},
                   body_length=len(body), stream=spec.streaming, retain=spec.retain_output,
                   timeout=runtime.settings.get("timeout_seconds", 300), plan=asdict(AttemptPlan()),
                   session_id="fixture", connection_scope="trial", verify_ssl=False)

    async def worker():
        previous = None
        try:
            while perf_counter_ns() < result.end:
                if previous is not None:
                    await asyncio.shield(previous.settled())
                handle = runtime.native.submit(_native.PreparedBody((body,), len(body)), command)
                previous = handle
                result.transport_outcomes["started"] += 1
                try:
                    value = await asyncio.shield(handle.result())
                except BaseException:
                    handle.cancel()
                    await asyncio.shield(handle.settled())
                    raise
                result.transport_outcomes[value.status] += 1
                if value.status != "succeeded":
                    result.failed += 1
                    result.fatal = value.error
                    break
                result.succeeded += 1
                result.accuracy_errors += not (
                    value.usage == {"prompt_tokens": 8, "completion_tokens": args.chunks,
                                    "total_tokens": args.chunks + 8}
                    and value.output_chars == args.chunks * 8
                    and len(value.samples) == (0 if args.non_stream else args.chunks))
                result.requests += result.contains(value.completed_ns)
                result.http_requests += 1
                result.http_ns += max(0, min(value.completed_ns, result.end) - max(value.started_ns, result.start))
                if result.contains(value.started_ns):
                    result.e2e.append((value.completed_ns - value.started_ns) / 1e6)
                    if value.samples:
                        result.ttft.append((value.samples[0][0] - value.started_ns) / 1e6)
                for at, chars, _components in value.samples:
                    if result.contains(at):
                        result.events += 1
                        result.chars += chars
        finally:
            if previous is not None:
                await asyncio.shield(previous.settled())
    return worker
