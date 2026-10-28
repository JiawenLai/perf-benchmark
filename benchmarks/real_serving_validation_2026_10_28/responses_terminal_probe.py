"""One explicitly scheduled Responses POST, retaining terminal facts without output text.

prepare is offline. run writes its one-shot marker before the POST, disables
redirects and retries, and cannot be run again against the same prepared folder.
This is external diagnostic evidence, never a formal Run or replacement metric.
"""

import argparse
import asyncio
from collections import Counter
import hashlib
import json
from pathlib import Path
from time import time_ns

import aiohttp
import orjson


def sha(value):
    return hashlib.sha256(value).hexdigest()


def save(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n")


async def request_from_config(path):
    from perf_benchmark.app.config import load_config
    from perf_benchmark.core.models import Session, Turn
    from perf_benchmark.pipeline.contracts.executor import AttemptInput, ExecutorTrial
    from perf_benchmark.pipeline.preparation.payloads import BlobStore
    from perf_benchmark.plugins import create_registry

    config, base_dir = load_config(path)
    pipeline = config["pipeline"]
    if pipeline["normalization"]["plugin"] != "openai-responses" or pipeline["executor"]["plugin"] != "openai-responses":
        raise ValueError("probe requires the original Responses normalization and executor")
    settings = pipeline["executor"]["settings"]
    if settings.get("cache_isolation", "none") != "none":
        raise ValueError("original diagnostic must have cache isolation disabled")
    source = Path(pipeline["loader"]["settings"]["data_files"])
    if not source.is_absolute():
        source = base_dir / source
    with source.open() as stream:
        record = json.loads(next(line for line in stream if line.strip()))
    registry = create_registry()
    normalizer = registry.bind("normalization", "openai-responses", pipeline["normalization"]["settings"]).plugin
    drafts = list(normalizer.normalize_record(record, 0))
    if len(drafts) != 1:
        raise ValueError("probe requires the original single request")
    draft = drafts[0]
    store = BlobStore()
    ref = store.append(orjson.dumps(draft.request))
    store.seal()
    try:
        turn = Turn(ref, id="external-probe-turn", input_kind=draft.input_kind,
                    context_mode=draft.context_mode, profile=draft.profile)
        session = Session(id="external-probe-session", turns=[turn])
        session.link()
        plugin = registry.bind("executor", "openai-responses", settings).plugin
        spec = plugin.build_request(AttemptInput.capture(session, turn, {}, attempt=1, payloads=store),
                                    plugin.settings_for_trial(ExecutorTrial("external-probe")))
        prepared = await spec.build_body(spec)
        try:
            body = b"".join(prepared.segments)
        finally:
            prepared.release()
        decoded = json.loads(body)
        if decoded.get("max_output_tokens") != 32 or decoded.get("stream") is not True:
            raise ValueError("probe must retain the original cap32 streaming request")
        summary = {"config": str(path.resolve()), "config_sha256": sha(path.read_bytes()),
                   "source": str(source.resolve()), "source_sha256": sha(source.read_bytes()),
                   "request_body_sha256": sha(body), "request_bytes": len(body),
                   "request_canonical_sha256": sha(orjson.dumps(decoded, option=orjson.OPT_SORT_KEYS)),
                   "input_sha256": sha(orjson.dumps(decoded.get("input"))),
                   "model": decoded.get("model"), "max_output_tokens": decoded.get("max_output_tokens"),
                   "stream": decoded.get("stream"), "store": decoded.get("store"),
                   "chat_template_kwargs_present": "chat_template_kwargs" in decoded,
                   "thinking_parameter_present": "thinking" in decoded or "think" in decoded,
                   "url": spec.url, "scope": "external diagnostic; no formal metrics or generated text retained"}
        return summary, body, dict(spec.headers)
    finally:
        store.close()


def terminal_fields(event, event_name):
    response = event.get("response") or {}
    details = response.get("incomplete_details")
    reason = details.get("reason") if isinstance(details, dict) else None
    known = {"max_output_tokens", "content_filter", "steered"}
    if reason is not None and reason not in known:
        reason = {"unrecognized_reason_sha256": sha(str(reason).encode())}
    error = response.get("error")
    if error is not None:
        code = error.get("code") if isinstance(error, dict) else None
        if not (isinstance(code, str) and 0 < len(code) <= 128
                and code.isascii() and all(char.isalnum() or char in "_-.:" for char in code)):
            code = None
        error = {"present": True, "payload_sha256": sha(orjson.dumps(error)),
                 "code": code,
                 "keys": sorted(error) if isinstance(error, dict) else None}
    usage = response.get("usage")
    selected_usage = None
    if isinstance(usage, dict):
        selected_usage = {key: usage[key] for key in ("input_tokens", "output_tokens", "total_tokens")
                          if type(usage.get(key)) is int}
        for key, names in (("input_tokens_details", ("cached_tokens",)),
                           ("output_tokens_details", ("reasoning_tokens",))):
            if isinstance(usage.get(key), dict):
                selected_usage[key] = {name: usage[key][name] for name in names if type(usage[key].get(name)) is int}
    status = response.get("status")
    return {"event_type": event.get("type"), "sse_event_name": event_name,
            "status": status if status in {"completed", "failed", "incomplete", "cancelled"} else None,
            "incomplete_details_present": "incomplete_details" in response,
            "incomplete_details": {"reason": reason} if details is not None else None,
            "error_field_present": "error" in response, "error": error,
            "usage": selected_usage, "captured_unixtime_ns": time_ns(),
            "terminal_payload_sha256": sha(orjson.dumps(event))}


async def run(args):
    manifest = json.loads((args.prepared / "manifest.json").read_text())
    summary, body, headers = await request_from_config(Path(manifest["config"]))
    if summary != manifest:
        raise ValueError("original request or source changed since preparation")
    report_path = args.prepared / "terminal-diagnostic.json"
    report = {"request": summary, "post_attempted": True, "started_unixtime_ns": time_ns(),
              "terminals": [], "done_observed": False, "eof_observed": False,
              "event_counts": {}, "generated_text_saved": False, "credentials_saved": False}
    # Exclusive creation consumes this prepared folder's single authorized attempt.
    with report_path.open("x") as stream:
        stream.write(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
    counts = Counter()
    data, event_name = [], None
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=180, connect=10), trust_env=False) as client:
            async with client.post(summary["url"], data=body, headers=headers, allow_redirects=False) as result:
                report["http_status"] = result.status
                report["content_type"] = result.headers.get("Content-Type")
                if result.status != 200:
                    raw = await result.read()
                    report.update(error_response_sha256=sha(raw), error_response_bytes=len(raw))
                else:
                    async for raw_line in result.content:
                        line = raw_line.decode("utf-8").rstrip("\r\n")
                        if not line:
                            if data:
                                payload = "\n".join(data)
                                if payload == "[DONE]":
                                    report["done_observed"] = True
                                else:
                                    event = json.loads(payload)
                                    kind = event.get("type")
                                    if (isinstance(kind, str) and 0 < len(kind) <= 128 and kind.isascii()
                                            and all(char.isalnum() or char in "_." for char in kind)):
                                        counts[kind] += 1
                                    else:
                                        counts["other_event"] += 1
                                    if kind in {"response.completed", "response.failed", "response.incomplete"}:
                                        report["terminals"].append(terminal_fields(event, event_name))
                                data, event_name = [], None
                            continue
                        if line.startswith("data:"):
                            data.append(line[5:].removeprefix(" "))
                        elif line.startswith("event:"):
                            event_name = line[6:].removeprefix(" ")
                    report["eof_observed"] = True
                    report["partial_sse_event_at_eof"] = bool(data)
    except Exception as exc:
        # Error strings can echo server text; retain only their stable class.
        report["diagnostic_error_type"] = type(exc).__name__
    report.update(finished_unixtime_ns=time_ns(), event_counts=dict(counts))
    report["terminal_cause_observed"] = bool(report["terminals"])
    save(report_path, report)
    print(report_path)
    return 0 if report["terminal_cause_observed"] else 1


async def prepare(args):
    args.output.mkdir(parents=True, exist_ok=False)
    summary, _, _ = await request_from_config(args.config)
    save(args.output / "manifest.json", summary)
    print(args.output / "manifest.json")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    preparation = commands.add_parser("prepare")
    preparation.add_argument("--config", type=Path, required=True)
    preparation.add_argument("--output", type=Path, required=True)
    execution = commands.add_parser("run")
    execution.add_argument("--prepared", type=Path, required=True)
    options = parser.parse_args()
    if options.command == "prepare":
        asyncio.run(prepare(options))
    else:
        raise SystemExit(asyncio.run(run(options)))
