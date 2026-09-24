"""Manual offline benchmark; run from repository root with PYTHONPATH=.

No persistent generation cache is used. The tokenizer is loaded once before timing.
"""

import argparse
import asyncio
import hashlib
import json
from pathlib import Path
import statistics
import tempfile
import time

import pyarrow.parquet as pq

from perf_benchmark.core.tokenization import ModelTokenizer
from perf_benchmark.corpus.generation import generate
from perf_benchmark.corpus.profile import analyze
from perf_benchmark.corpus.service import prepared_source
from perf_benchmark.corpus.source import analyze_source


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tokenizer", type=Path, required=True)
    parser.add_argument("--repeat", type=int, default=3)
    parser.add_argument("--analyze", action="store_true")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.repeat < 1:
        parser.error("--repeat must be positive")
    model = {"path": str(args.tokenizer.resolve()), "context_tokens": 32768,
             "template_options": {"enable_thinking": False}}
    tokenizer = ModelTokenizer(model["path"], template_options=model["template_options"])
    identity = tokenizer.fingerprint
    results = {"tokenizer_fingerprint": identity, "analyze": args.analyze, "cases": {}}
    for mode in ("string", "tokenid", "random"):
        recipe = {"model": model, "mode": mode, "sessions": 100 if mode == "random" else 1000,
                  "seed": 42, "output_tokens": 128}
        if mode == "random":
            recipe.update(lengths=[{"turns": [{"input_tokens": 2048, "output_tokens": 128}]}],
                          scenarios=[{"name": "default", "shared_prefix_tokens": 512, "prefix_groups": 2}])
        else:
            recipe["input"] = 2048
            if mode == "tokenid":
                recipe["shared_prefix_tokens"] = 1024
        durations, digests = [], set()
        for _ in range(args.repeat):
            with tempfile.TemporaryDirectory() as temporary:
                directory = Path(temporary)
                start = time.perf_counter()
                generate(recipe, tokenizer, directory)
                if args.analyze:
                    asyncio.run(analyze_source(prepared_source(directory), Path.cwd(),
                                              lambda sessions: analyze(sessions, tokenizer, directory / "profile")))
                durations.append(time.perf_counter() - start)
                rows = pq.read_table(directory / "data.parquet").to_pylist()
                digests.add(hashlib.sha256(json.dumps(rows, sort_keys=True).encode()).hexdigest())
        if len(digests) != 1:
            raise AssertionError("generation changed across repetitions")
        result = {"recipe": recipe, "seconds": durations, "median_seconds": statistics.median(durations),
                  "rows_sha256": digests.pop()}
        results["cases"][mode] = result
        print(mode, json.dumps(result), flush=True)
    args.output.write_text(json.dumps(results, indent=2) + "\n")


if __name__ == "__main__":
    main()
