"""Compare fresh corpus generation against a Git revision in isolated processes.

Run with PYTHONPATH=. and an explicit local tokenizer. Every sample gets a new
temporary cache and output directory. Raw datasets are removed after hashing.
The first_generate phase times service.execute, including tokenizer loading,
fingerprints, generation, profiling, cache publication and output materialization;
Python startup/imports before that entry point are excluded. The generation phase
loads and warms the tokenizer before timing generate().

The default compares the baseline with the production batch implementation.
Explicit native/combined variants bypass model-specific decode postprocessing
for diagnostics only; that candidate is not part of production generation.
"""

import argparse
import asyncio
import hashlib
import importlib.metadata
import json
from pathlib import Path
import resource
import statistics
import subprocess
import sys
import tempfile
import time
from types import ModuleType


ROOT = Path(__file__).resolve().parents[2]
SOURCES = ("perf_benchmark/core/tokenization.py", "perf_benchmark/corpus/text_workloads.py")


def baseline_module(revision, path, name):
    source = subprocess.check_output(["git", "show", f"{revision}:{path}"], cwd=ROOT)
    module = ModuleType(name)
    module.__package__ = name.rpartition(".")[0]
    exec(compile(source, f"{revision}:{path}", "exec"), module.__dict__)
    return module


def recipe_for(task):
    model = {"path": task["tokenizer"], "context_tokens": 32768,
             "template_options": {"enable_thinking": False}}
    recipe = {"model": model, "mode": task["mode"], "sessions": task["sessions"], "seed": -42}
    if task["mode"] == "random":
        recipe["lengths"] = [{"turns": [{"input_tokens": task["input_tokens"], "output_tokens": 128}]}]
    else:
        model.pop("template_options")
        recipe["input_items"] = task["items"]
        if task["mode"] == "embedding":
            recipe["input"] = task["input_tokens"]
        else:
            recipe.update(query_tokens=task["query_tokens"], document_tokens=task["input_tokens"])
    return recipe


def validate(directory, recipe, tokenizer):
    import pyarrow.parquet as pq

    from perf_benchmark.corpus.requests import request_token_ids

    rows = pq.read_table(directory / "data.parquet").to_pylist()
    assert len(rows) == recipe["sessions"]
    if recipe["mode"] == "random":
        for row in rows:
            request = {**row, **{key: json.loads(row[key]) for key in
                       ("messages", "tools", "tool_choice", "chat_template_kwargs") if row.get(key) is not None}}
            assert len(request_token_ids(tokenizer, request)) == row["input_tokens"] == recipe["lengths"][0]["turns"][0]["input_tokens"]
    else:
        lengths = pq.read_table(directory / "profile" / "lengths.parquet").to_pylist()
        assert len(lengths) == len(rows)
        for index, (row, profile) in enumerate(zip(rows, lengths, strict=True)):
            texts = row["input"] if recipe["mode"] == "embedding" else [row["query"], *row["documents"]]
            counts = [len(tokenizer.encode(text)) for text in texts]
            assert all(texts) and all(counts)
            assert profile["session"] == index and profile["input_items"] == recipe["input_items"]
            assert counts == profile["text_tokens"]
            assert sum(counts) == profile["input_tokens"] == row["input_tokens"]
            query = 0 if recipe["mode"] == "embedding" else counts.pop(0)
            assert all(query + count <= recipe["model"]["context_tokens"] for count in counts)
    hashes = {}
    for path in sorted(directory.rglob("*")):
        if path.is_file():
            with path.open("rb") as stream:
                hashes[str(path.relative_to(directory))] = hashlib.file_digest(stream, "sha256").hexdigest()
    return hashes


def worker(task):
    from perf_benchmark.core.tokenization import ModelTokenizer
    from perf_benchmark.corpus import cache, generation, service, text_workloads

    old_tokenization = baseline_module(task["baseline"], SOURCES[0], "perf_benchmark.core._baseline_tokenization")
    old_text = baseline_module(task["baseline"], SOURCES[1], "perf_benchmark.corpus._baseline_text")

    class NativeTokenizer(ModelTokenizer):
        def decode(self, tokens):
            return self._tokenizer.backend_tokenizer.decode(tokens, skip_special_tokens=False)

    tokenizer_class = (old_tokenization.ModelTokenizer if task["variant"] == "baseline" else
                       NativeTokenizer if task["variant"] in {"native", "combined"} else ModelTokenizer)
    if task["variant"] in {"baseline", "native"}:
        text_workloads.generate_text_workload = old_text.generate_text_workload
    service.ModelTokenizer = tokenizer_class
    recipe = recipe_for(task)
    with tempfile.TemporaryDirectory(prefix="corpus-generation-compare-") as temporary:
        root = Path(temporary)
        directory = root / "output"
        if task["phase"] == "first_generate":
            import yaml

            cache.cache_root = lambda: root / "cache"
            config = root / "recipe.yaml"
            config.write_text(yaml.safe_dump(recipe))
            start = time.perf_counter()
            result = asyncio.run(service.execute("generate", config, directory))
            seconds = time.perf_counter() - start
            assert result["cache_hit"] is False
        else:
            tokenizer = tokenizer_class(task["tokenizer"], template_options=recipe["model"].get("template_options"))
            _ = tokenizer.fingerprint, tokenizer.ordinary
            tokenizer.encode("warmup")
            directory.mkdir()
            start = time.perf_counter()
            generation.generate(recipe, tokenizer, directory)
            seconds = time.perf_counter() - start
        peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        peak_mib = peak / (1024**2 if sys.platform == "darwin" else 1024)
        reference = old_tokenization.ModelTokenizer(task["tokenizer"], template_options=recipe["model"].get("template_options"))
        hashes = validate(directory, recipe, reference)
    return {**task, "seconds": seconds, "peak_rss_mib": peak_mib, "hashes": hashes,
            "tokenizer_fingerprint": reference.fingerprint, "counts_verified": True}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tokenizer", type=Path)
    parser.add_argument("--baseline", default="HEAD")
    parser.add_argument("--sessions", type=int, default=128)
    parser.add_argument("--input-tokens", type=int, default=2048)
    parser.add_argument("--query-tokens", type=int, default=128)
    parser.add_argument("--items", type=int, default=4)
    parser.add_argument("--repeat", type=int, default=5)
    parser.add_argument("--modes", nargs="+", choices=("embedding", "rerank", "random"), default=["embedding", "rerank"])
    parser.add_argument("--variants", nargs="+", choices=("baseline", "batch", "native", "combined"), default=["baseline", "batch"])
    parser.add_argument("--phases", nargs="+", choices=("generation", "first_generate"), default=["generation", "first_generate"])
    parser.add_argument("--output", type=Path)
    parser.add_argument("--worker", help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.worker:
        print(json.dumps(worker(json.loads(args.worker))))
        return
    if args.tokenizer is None or args.output is None:
        parser.error("--tokenizer and --output are required")
    if min(args.sessions, args.input_tokens, args.query_tokens, args.items, args.repeat) < 1:
        parser.error("sample sizes and repeat must be positive")
    if "baseline" not in args.variants:
        parser.error("--variants must include baseline")
    revision = subprocess.check_output(["git", "rev-parse", args.baseline], cwd=ROOT, text=True).strip()
    report = {"baseline": revision, "tokenizer": str(args.tokenizer.resolve()),
              "versions": {name: importlib.metadata.version(name) for name in ("transformers", "tokenizers", "numpy", "pyarrow")},
              "working_sources": {name: hashlib.sha256((ROOT / name).read_bytes()).hexdigest() for name in SOURCES},
              "samples": [], "summary": []}
    for mode in args.modes:
        variants = [value for value in args.variants if mode != "random" or value not in {"batch", "combined"}]
        for phase in args.phases:
            reference_hashes = None
            for repetition in range(args.repeat):
                order = variants[repetition % len(variants):] + variants[:repetition % len(variants)]
                for variant in order:
                    task = {"baseline": revision, "tokenizer": report["tokenizer"], "mode": mode, "phase": phase,
                            "variant": variant, "repetition": repetition, "sessions": args.sessions,
                            "input_tokens": args.input_tokens, "query_tokens": args.query_tokens, "items": args.items}
                    process = subprocess.run([sys.executable, str(Path(__file__).resolve()), "--worker", json.dumps(task)],
                                             cwd=ROOT, text=True, capture_output=True)
                    if process.returncode:
                        report["failure"] = {**task, "returncode": process.returncode, "stdout": process.stdout, "stderr": process.stderr}
                        args.output.write_text(json.dumps(report, indent=2) + "\n")
                        process.check_returncode()
                    sample = json.loads(process.stdout)
                    if process.stderr:
                        sample["stderr"] = process.stderr
                    report["samples"].append(sample)
                    args.output.write_text(json.dumps(report, indent=2) + "\n")
                    if reference_hashes is None:
                        reference_hashes = sample["hashes"]
                    assert sample["hashes"] == reference_hashes, f"artifact mismatch: {mode}/{phase}/{variant}/{repetition}"
                print(f"{mode}/{phase}: repetition {repetition + 1}/{args.repeat}, artifacts and counts equal", flush=True)
            for variant in variants:
                samples = [sample for sample in report["samples"] if
                           (sample["mode"], sample["phase"], sample["variant"]) == (mode, phase, variant)]
                report["summary"].append({"mode": mode, "phase": phase, "variant": variant,
                                          "median_seconds": statistics.median(sample["seconds"] for sample in samples),
                                          "median_peak_rss_mib": statistics.median(sample["peak_rss_mib"] for sample in samples)})
            args.output.write_text(json.dumps(report, indent=2) + "\n")
    report["artifacts_equal"] = True
    report["complete"] = True
    args.output.write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps(report["summary"], indent=2))


if __name__ == "__main__":
    main()
