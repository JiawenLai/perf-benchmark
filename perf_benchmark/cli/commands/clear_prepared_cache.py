from __future__ import annotations

import json
from pathlib import Path

from perf_benchmark.datasets.preparation.cache import PreparedDatasetCache


def add_clear_prepared_cache_arguments(subparsers) -> None:
    parser = subparsers.add_parser(
        "clear-prepared-cache", help="clear reusable Prepared Dataset artifacts"
    )
    parser.add_argument("--work-dir", required=True, metavar="PATH")


def run_clear_prepared_cache(args) -> int:
    work_dir = Path(args.work_dir).expanduser().resolve()
    removed = PreparedDatasetCache(work_dir / "cache").cleanup()
    print(json.dumps({"work_dir": str(work_dir), "removed": removed}))
    return 0
