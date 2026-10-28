"""Copy old formal exports once; hash source and native ABI before v13 edits."""
from __future__ import annotations

import argparse
import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
import shutil
import subprocess


def digest(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[2]
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=False)
    exports = [
        ".scratch/real-serving-2026-10-28/normalization-sglang-ready/formal-evidence.json",
        ".scratch/real-serving-2026-10-28/normalization-sglang-responses-cap256/formal-evidence.json",
        "benchmarks/reports/real-serving-2026-10-28/sglang-seven-tools/r01-random-c1-ours/raw-resultreader.json",
        "benchmarks/reports/real-serving-2026-10-28/sglang-seven-tools/r01-random-c4-ours/raw-resultreader.json",
    ]
    sources = [
        "perf_benchmark/plugins/executor/openai_responses/rust/src/decoder.rs",
        "perf_benchmark/runtime/http/rusthttp/src/lib.rs",
        "perf_benchmark/runtime/http/rusthttp/src/types.rs",
        "perf_benchmark/runtime/http/rusthttp/src/http.rs",
        "perf_benchmark/runtime/http/rusthttp/src/binding.rs",
        "perf_benchmark/runtime/http/native_result.py",
        "perf_benchmark/runtime/http/rust_executor.py",
        "perf_benchmark/core/models.py",
        "perf_benchmark/pipeline/results/measurement.py",
        "perf_benchmark/plugins/metrics/standard/distribution_calculations.py",
        "perf_benchmark/plugins/metrics/standard/formulas.py",
        "perf_benchmark/plugins/saver/sqlite/schema.py",
        "perf_benchmark/plugins/saver/sqlite/entities.py",
    ]
    manifest = {
        "created_at": datetime.now(timezone.utc).isoformat(),
        "purpose": "Pre-fix v12 immutable exports; old databases are untouched",
        "git_head": subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=root, text=True).strip(),
        "exports": [], "source_hashes": [], "native_hashes": [],
    }
    for relative in exports:
        source = root / relative
        destination = output / "exports" / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, destination)
        before, after = digest(source), digest(destination)
        if before != after:
            raise RuntimeError(f"Copy verification failed: {relative}")
        manifest["exports"].append({"source": relative, "sha256": before,
                                    "bytes": source.stat().st_size,
                                    "copy": str(destination.relative_to(output))})
    for relative in sources:
        source = root / relative
        manifest["source_hashes"].append({"source": relative, "sha256": digest(source)})
    for source in sorted((root / "perf_benchmark").glob("_native*.so")):
        manifest["native_hashes"].append({"source": str(source.relative_to(root)),
                                          "sha256": digest(source),
                                          "bytes": source.stat().st_size})
    (output / "manifest.json").write_text(
        json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(json.dumps({"output": str(output), "exports": len(exports),
                      "source_hashes": len(sources),
                      "native_hashes": len(manifest["native_hashes"])}))


if __name__ == "__main__":
    main()
