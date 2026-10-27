"""Verify AgentX v3 against fixed official payloads and compare counting modes.

Examples (paths are explicit; no downloads or serving calls):
  uv run python benchmarks/agentx_reconstruction_parity.py verify \
    --config recipe.yaml --reference official-reference --prepared prepared \
    --output verification
  uv run python benchmarks/agentx_reconstruction_parity.py benchmark \
    --config recipe.yaml --reference official-reference --output comparison

Benchmark order is fixed: scalar/batch, batch/scalar, scalar/batch. Each of the
six preparations uses a fresh process and the same product preparation pipeline.
Only ModelTokenizer.count_chat_batch's implementation changes temporarily.
"""
from __future__ import annotations

import argparse
from array import array
from contextlib import contextmanager
import hashlib
import importlib.metadata
import json
import os
from pathlib import Path
import platform
import resource
import statistics
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import pyarrow.parquet as pq  # noqa: E402

from perf_benchmark.core.tokenization import ModelTokenizer, tokenizer_assets  # noqa: E402
from perf_benchmark.corpus.common import local_path, read_yaml  # noqa: E402

OFFICIAL_REVISION = "0f885254c30522e58b601848ca70d5bed1662694"
ORDER = (("scalar", "batch"), ("batch", "scalar"), ("scalar", "batch"))


def canonical(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def digest(value):
    return hashlib.sha256(canonical(value).encode()).hexdigest()


def file_sha(path):
    with Path(path).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def save(path, value):
    with Path(path).open("x") as stream:
        json.dump(value, stream, ensure_ascii=False, indent=2, allow_nan=False)
        stream.write("\n")


def implementation():
    files = sorted((ROOT / "perf_benchmark/corpus").rglob("*.py"))
    files += [ROOT / "perf_benchmark/core/tokenization.py"]
    return {"head": subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip(),
            "files": {str(path.relative_to(ROOT)): file_sha(path) for path in files},
            "benchmark_sha256": file_sha(Path(__file__)),
            "dependencies": {name: importlib.metadata.version(name) for name in ("transformers", "tokenizers", "pyarrow")}}


def identity(root_id, path):
    return canonical([root_id, list(path)])


def source_requests(path):
    def walk(root_id, requests, prefix=()):
        for index, request in enumerate(requests):
            source_path = (*prefix, index)
            if request["type"] == "subagent":
                yield from walk(root_id, request["requests"], source_path)
            elif request["type"] in {"n", "s"}:
                yield identity(root_id, source_path), request
            else:
                raise ValueError(f"unsupported source request kind: {request['type']}")

    with Path(path).open() as stream:
        for line in stream:
            if line.strip():
                row = json.loads(line)
                yield from walk(row["id"], row["requests"])


def reference_identity(row):
    path = [row["source_outer_idx"]]
    if row["source_inner_idx"] is not None:
        path.append(row["source_inner_idx"])
    return identity(row["source_trace_id"], path)


def messages_facts(messages):
    if not isinstance(messages, list) or not messages:
        raise ValueError("expected a nonempty Chat snapshot")
    if not all(isinstance(message.get("content"), str) for message in messages):
        raise ValueError("this fixed reference uses text-only Chat content")
    return {"messages_sha256": digest(messages), "message_roles": [message["role"] for message in messages],
            "message_keys": [sorted(message) for message in messages],
            "content_utf8_sha256": [hashlib.sha256(message["content"].encode()).hexdigest() for message in messages]}


def read_recipe(path):
    config = read_yaml(path)
    base = Path(path).resolve().parent
    if config.get("source") != "agentx" or config.get("mode") != "causal":
        raise ValueError("this verification requires AgentX causal preparation")
    if {"workers", "queue_capacity", "cache_max_bytes"} & config.keys():
        raise ValueError("AgentX Chat does not use native sampler worker/cache settings")
    return config, base


def build_reference(config_path, reference, output):
    """Encode the original official snapshots once, outside all timed runs."""
    config, base = read_recipe(config_path)
    reference = Path(reference).resolve()
    manifest = json.loads((reference / "official-manifest.json").read_text())
    source = local_path(base, config["input"])
    corpus = local_path(base, config["text_corpus"])
    if manifest["official_revision"] != OFFICIAL_REVISION:
        raise ValueError("official reference revision does not match 1.0.7")
    if config.get("seed", 0) != manifest["seed"] or file_sha(source) != manifest["input_sha256"]:
        raise ValueError("source or seed differs from the fixed official reference")
    if file_sha(corpus) != manifest["corpus_asset_sha256"]:
        raise ValueError("text corpus differs from the official reference asset")
    tokenizer = ModelTokenizer(local_path(base, config["model"]["path"]))
    assets = tokenizer_assets(tokenizer.path)
    if any(value != manifest["tokenizer_assets_sha256"].get(name) for name, value in assets["files"].items()):
        raise ValueError("target tokenizer assets differ from the official reference")
    sources = {}
    for key, request in source_requests(source):
        if key in sources:
            raise ValueError("source request identity is duplicated")
        sources[key] = request
    expected = {}
    with (reference / "official-chat-payloads.jsonl").open() as stream:
        for line in stream:
            row = json.loads(line)
            key = reference_identity(row)
            if key in expected or key not in sources:
                raise ValueError("official source identities are duplicated or unknown")
            source_row, payload = sources[key], row["payload"]
            if payload.get("tools") is not None:
                raise ValueError("this reference verifier requires text messages without a tools payload")
            facts = messages_facts(payload["messages"])
            ids = tokenizer.encode_chat(payload["messages"])
            encoded = array("I", ids)
            if encoded.itemsize != 4:
                raise ValueError("token ID digest requires 32-bit unsigned integers")
            if sys.byteorder != "little":
                encoded.byteswap()
            output_budget = payload["max_completion_tokens"]
            if output_budget != max(1, source_row["out"]):
                raise ValueError("official output budget differs from source minimum-one contract")
            expected[key] = {**facts, "input_tokens": len(ids),
                             "template_token_ids_sha256_u32le": hashlib.sha256(encoded.tobytes()).hexdigest(),
                             "source_input_tokens": source_row["in"], "source_output_tokens": source_row["out"],
                             "requested_output_tokens": output_budget}
    if set(expected) != set(sources):
        raise ValueError("official snapshots do not cover every source request")
    catalog = {"official_revision": OFFICIAL_REVISION, "source": str(source), "source_sha256": file_sha(source),
               "reference_payloads_sha256": file_sha(reference / "official-chat-payloads.jsonl"),
               "reference_manifest_sha256": file_sha(reference / "official-manifest.json"),
               "text_corpus": str(corpus), "text_corpus_sha256": file_sha(corpus),
               "config": config, "tokenizer_assets": assets, "tokenizer_fingerprint": tokenizer.fingerprint,
               "template_options": tokenizer.options, "requests": len(expected), "entries": expected,
               "token_semantics": "official messages encoded once with identical target tokenizer/template; matching full messages bytes and these counts is reused in six timed runs"}
    save(output, catalog)
    return catalog


def verify_prepared(directory, catalog):
    """Compare every formal field/byte with the reference, without re-tokenizing."""
    directory = Path(directory)
    manifest = read_yaml(directory / "manifest.yaml")
    if manifest["version"] != 3 or manifest["source"] != "agentx":
        raise ValueError("expected the new AgentX artifact v3, without an old-format fallback")
    inputs = {str(Path(item["path"]).resolve()): item["sha256"] for item in manifest["inputs"]}
    for name in ("source", "text_corpus"):
        if inputs.get(catalog[name]) != catalog[f"{name}_sha256"]:
            raise ValueError(f"prepared manifest is missing the matching {name} input")
    if manifest["tokenizer_fingerprint"] != catalog["tokenizer_fingerprint"]:
        raise ValueError("prepared tokenizer/template fingerprint mismatch")
    seen, zero_output = set(), 0
    rows_digest, bodies_digest = hashlib.sha256(), hashlib.sha256()
    parquet = pq.ParquetFile(directory / "data.parquet")
    for batch in parquet.iter_batches(batch_size=1):
        for row in batch.to_pylist():
            meta = json.loads(row["metadata_json"])
            key = identity(row["source_session_id"], meta["source_request_path"])
            if key in seen or key not in catalog["entries"]:
                raise ValueError(f"duplicated/unknown prepared source identity: {key}")
            seen.add(key)
            expected = catalog["entries"][key]
            request = json.loads(row["request_json"])
            if row["artifact_version"] != 3 or row["input_kind"] != "chat" or set(request) != {"messages"}:
                raise ValueError(f"unexpected prepared Chat request shape: {key}")
            facts = messages_facts(request["messages"])
            if any(facts[field] != expected[field] for field in facts):
                raise ValueError(f"messages structure/content bytes differ from official: {key}")
            for field in ("input_tokens", "source_output_tokens", "requested_output_tokens"):
                if row[field] != expected[field]:
                    raise ValueError(f"{field} differs from reference: {key}")
            if (meta["source_input_tokens"] != expected["source_input_tokens"]
                    or meta["input_token_count_method"] != "local_chat_template"):
                raise ValueError(f"source count/template provenance mismatch: {key}")
            if row["input_tokens"] + row["requested_output_tokens"] > catalog["config"]["model"]["context_tokens"]:
                raise ValueError(f"full Chat input plus requested output exceeds context: {key}")
            zero_output += row["source_output_tokens"] == 0
            semantic = {**row, "request_json": request, "metadata_json": meta,
                        "causal_json": json.loads(row["causal_json"]) if row["causal_json"] else None}
            rows_digest.update(canonical(semantic).encode() + b"\n")
            bodies_digest.update(canonical([key, request]).encode() + b"\n")
    if seen != set(catalog["entries"]) or len(seen) != manifest["rows"] or len(seen) != parquet.metadata.num_rows:
        raise ValueError("prepared source request denominator differs from reference")
    return {"passed": True, "requests": len(seen), "source_identities_equal": True,
            "messages_structure_and_bytes_equal": True, "output_budgets_equal": True,
            "token_semantics_equal": True,
            "token_equivalence_basis": "identical full messages + tokenizer/template assets, with official template IDs/counts computed once in reference catalog",
            "zero_output_retained": zero_output, "canonical_formal_rows_sha256": rows_digest.hexdigest(),
            "ordered_request_bodies_sha256": bodies_digest.hexdigest(),
            "parquet_sha256": file_sha(directory / "data.parquet")}


@contextmanager
def counting_mode(mode, measurements):
    original = ModelTokenizer.count_chat_batch

    def count(self, conversations):
        start = time.perf_counter_ns()
        try:
            if mode == "scalar":
                return [len(self.encode_chat(messages)) for messages in conversations]
            return original(self, conversations)
        finally:
            measurements["calls"] += 1
            measurements["requests"] += len(conversations)
            measurements["elapsed_ns"] += time.perf_counter_ns() - start

    ModelTokenizer.count_chat_batch = count
    try:
        yield
    finally:
        ModelTokenizer.count_chat_batch = original


def worker(args):
    from perf_benchmark.corpus.trace_prepare import prepare_trace

    catalog = json.loads(args.catalog.read_text())
    config, base = read_recipe(args.config)
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=False)
    before = implementation()
    host_load_start = list(os.getloadavg())
    measurements = {"calls": 0, "requests": 0, "elapsed_ns": 0}
    try:
        cpu_start, start = time.process_time(), time.perf_counter_ns()
        with counting_mode(args.mode, measurements):
            prepare_trace(config, base, output / "prepared")
        elapsed = (time.perf_counter_ns() - start) / 1e9
        cpu = time.process_time() - cpu_start
        rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * (1 if sys.platform == "darwin" else 1024)
        # Peak RSS and timing above stop before this read-only artifact check.
        verified = verify_prepared(output / "prepared", catalog)
        if measurements["requests"] != catalog["requests"]:
            raise ValueError("counting did not validate every source request exactly once")
        after = implementation()
        if before != after:
            raise ValueError("owning implementation/dependencies changed during preparation")
        result = {"mode": args.mode, "prepare_elapsed_s": elapsed, "prepare_cpu_s": cpu,
                  "counting_elapsed_s": measurements["elapsed_ns"] / 1e9,
                  "counting_calls": measurements["calls"], "counted_requests": measurements["requests"],
                  "prepare_peak_rss_bytes": rss, "verification": verified,
                  "host_load_start": host_load_start, "host_load_end": list(os.getloadavg()),
                  "implementation": before, "prepared_directory": str(output / "prepared")}
        save(output / "result.json", result)
        print(canonical({"mode": args.mode, "prepare_elapsed_s": elapsed, "result": str(output / "result.json")}))
    except BaseException as error:
        save(output / "failure.json", {"error_type": type(error).__name__, "error": str(error),
                                       "counting": measurements, "implementation_before": before})
        raise


def benchmark(args, catalog):
    root = args.output.resolve()
    before = implementation()
    plan = {"order": ORDER, "pairs": 3, "fresh_process_each_preparation": True, "seed": catalog["config"].get("seed", 0),
            "implementation": before, "config": catalog["config"], "reference_catalog_sha256": file_sha(root / "reference-catalog.json"),
            "environment": {"python": platform.python_version(), "platform": platform.platform(),
                            "cpu_count": os.cpu_count(), "TOKENIZERS_PARALLELISM": os.environ.get("TOKENIZERS_PARALLELISM"),
                            "RAYON_NUM_THREADS": os.environ.get("RAYON_NUM_THREADS")},
            "timing_scope": "product prepare_trace includes tokenizer/corpus loading, reconstruction, counting and publication; excludes process/module startup and post-prepare verification",
            "cache_scope": "fresh process/output, no claim of cold OS file cache", "performance_acceptance_scope": "offline representative preparation only, not LLM serving performance"}
    plan["host_isolation"] = "development machine; other user tasks may run; not isolated target-machine performance acceptance"
    save(root / "plan.json", plan)
    results = []
    for round_index, order in enumerate(ORDER, start=1):
        for position, mode in enumerate(order, start=1):
            directory = root / f"round-{round_index}-{position}-{mode}"
            command = [sys.executable, str(Path(__file__).resolve()), "_worker", "--config", str(args.config.resolve()),
                       "--catalog", str(root / "reference-catalog.json"), "--mode", mode, "--output", str(directory)]
            with (root / f"{directory.name}.stdout.log").open("x") as stdout, (root / f"{directory.name}.stderr.log").open("x") as stderr:
                process = subprocess.run(command, cwd=ROOT, stdout=stdout, stderr=stderr)
            if process.returncode:
                save(root / "failure.json", {"failed_run": directory.name, "exit_code": process.returncode,
                                             "completed_runs": len(results), "planned_order": ORDER})
                raise RuntimeError(f"benchmark stopped after failure: {directory}; all evidence retained")
            result = json.loads((directory / "result.json").read_text())
            if result["implementation"] != before:
                raise ValueError("implementation differs between fixed benchmark runs")
            results.append({"round": round_index, "position": position, **result})
            print(canonical({"phase": "completed_run", "round": round_index, "mode": mode,
                             "prepare_elapsed_s": result["prepare_elapsed_s"]}), flush=True)
    if implementation() != before:
        raise ValueError("implementation changed during fixed benchmark sequence")
    for field in ("canonical_formal_rows_sha256", "ordered_request_bodies_sha256", "parquet_sha256"):
        if len({result["verification"][field] for result in results}) != 1:
            raise ValueError(f"prepared artifacts differ across counting modes: {field}")
    summaries = {}
    for mode in ("scalar", "batch"):
        rows = [row for row in results if row["mode"] == mode]
        summaries[mode] = {field: {"values": [row[field] for row in rows], "median": statistics.median(row[field] for row in rows)}
                           for field in ("prepare_elapsed_s", "counting_elapsed_s", "prepare_peak_rss_bytes")}
    save(root / "report.json", {"passed": True, "plan": plan, "results": results, "summary": summaries,
         "all_artifacts_equal": True, "source_requests": catalog["requests"],
         "prepare_median_speedup_scalar_over_batch": summaries["scalar"]["prepare_elapsed_s"]["median"] / summaries["batch"]["prepare_elapsed_s"]["median"],
         "counting_median_speedup_scalar_over_batch": summaries["scalar"]["counting_elapsed_s"]["median"] / summaries["batch"]["counting_elapsed_s"]["median"]})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("verify", "benchmark"):
        command = commands.add_parser(name)
        command.add_argument("--config", type=Path, required=True)
        command.add_argument("--reference", type=Path, required=True)
        command.add_argument("--output", type=Path, required=True)
        if name == "verify":
            command.add_argument("--prepared", type=Path, required=True)
    internal = commands.add_parser("_worker")
    internal.add_argument("--config", type=Path, required=True)
    internal.add_argument("--catalog", type=Path, required=True)
    internal.add_argument("--mode", choices=("scalar", "batch"), required=True)
    internal.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.command == "_worker":
        worker(args)
        return
    args.output = args.output.resolve()
    args.output.mkdir(parents=True, exist_ok=False)
    catalog = build_reference(args.config, args.reference, args.output / "reference-catalog.json")
    if args.command == "verify":
        save(args.output / "verification.json", verify_prepared(args.prepared, catalog))
    else:
        benchmark(args, catalog)


if __name__ == "__main__":
    main()
